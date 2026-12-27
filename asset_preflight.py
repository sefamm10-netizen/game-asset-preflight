#!/usr/bin/env python3
"""Read-only, offline glTF/GLB preflight checks for game-development pipelines."""
from __future__ import annotations

import argparse
import base64
import binascii
import html
import json
import math
import os
import struct
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

VERSION = "0.1.1"
DEFAULT_MAX_BYTES = 128 * 1024 * 1024
MAX_ISSUES = 500
MAX_ITEMS = 100_000
ARRAYS = ("buffers", "bufferViews", "accessors", "images", "textures", "samplers",
          "materials", "meshes", "nodes", "skins", "animations", "scenes", "cameras")
COMPONENT_SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
TYPE_COMPONENTS = {"SCALAR": (1, 1), "VEC2": (1, 2), "VEC3": (1, 3),
                   "VEC4": (1, 4), "MAT2": (2, 2), "MAT3": (3, 3), "MAT4": (4, 4)}


def integer(value) -> bool:
    return type(value) is int


def nonnegative(value) -> bool:
    return integer(value) and value >= 0


def finite_number(value) -> bool:
    # Python bool is a subclass of int; it is not a JSON number here.
    return type(value) is int or (type(value) is float and math.isfinite(value))


def inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    location: str
    message: str


@dataclass
class AssetReport:
    asset: str
    findings: list[Finding] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    omitted_findings: int = 0

    def add(self, severity, code, location, message):
        if len(self.findings) < MAX_ISSUES:
            self.findings.append(Finding(severity, code, location, message))
        else:
            self.omitted_findings += 1
            if severity == "error":
                self.stats["omitted_errors"] = self.stats.get("omitted_errors", 0) + 1
            elif severity == "warning":
                self.stats["omitted_warnings"] = self.stats.get("omitted_warnings", 0) + 1

    def error(self, code, loc, msg):
        self.add("error", code, loc, msg)

    def warn(self, code, loc, msg):
        self.add("warning", code, loc, msg)

    @property
    def errors(self):
        return sum(f.severity == "error" for f in self.findings) + self.stats.get("omitted_errors", 0)

    @property
    def warnings(self):
        return sum(f.severity == "warning" for f in self.findings) + self.stats.get("omitted_warnings", 0)

    def to_dict(self):
        result = asdict(self)
        result["errors"] = self.errors
        result["warnings"] = self.warnings
        return result


class InvalidAsset(ValueError):
    pass


def strict_json(data: bytes):
    def bad_constant(name):
        raise InvalidAsset("Non-finite JSON number: " + name)
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise InvalidAsset("JSON number exceeds finite floating-point range")
        return number
    def unique_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise InvalidAsset("Duplicate JSON key")
            obj[key] = value
        return obj
    try:
        obj = json.loads(data.decode("utf-8-sig"), parse_constant=bad_constant,
                         object_pairs_hook=unique_pairs, parse_float=finite_float)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise InvalidAsset("Invalid UTF-8/JSON: " + str(exc)[:180]) from exc
    if not isinstance(obj, dict):
        raise InvalidAsset("The glTF document must be a JSON object.")
    return obj


def read_asset(path: Path, limit: int, report: AssetReport):
    if path.stat().st_size > limit:
        raise InvalidAsset("File exceeds the configured size limit.")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise InvalidAsset("File exceeds the configured size limit.")
    if path.suffix.lower() == ".gltf":
        return strict_json(raw), None
    if len(raw) < 20:
        raise InvalidAsset("GLB header or first chunk is incomplete.")
    magic, version, declared = struct.unpack_from("<4sII", raw)
    if magic != b"glTF" or version != 2:
        raise InvalidAsset("Expected a glTF 2.0 binary container.")
    if declared != len(raw):
        raise InvalidAsset("GLB header length does not match the file size.")
    offset, index, json_bytes, bin_length = 12, 0, None, None
    while offset < len(raw):
        if len(raw) - offset < 8:
            raise InvalidAsset("Truncated GLB chunk header.")
        length, chunk_type = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        if length % 4:
            raise InvalidAsset("GLB chunk length is not aligned to four bytes.")
        if offset + length > len(raw):
            raise InvalidAsset("GLB chunk extends beyond the container.")
        if index == 0 and chunk_type != b"JSON":
            raise InvalidAsset("The first GLB chunk is not JSON.")
        if chunk_type == b"JSON":
            if json_bytes is not None:
                raise InvalidAsset("Duplicate JSON chunk.")
            json_bytes = raw[offset:offset+length]
        elif chunk_type == b"BIN\x00":
            if bin_length is not None:
                raise InvalidAsset("Duplicate BIN chunk.")
            if index != 1:
                raise InvalidAsset("BIN chunk must immediately follow the JSON chunk.")
            bin_length = length
        else:
            report.warn("UNKNOWN_GLB_CHUNK", f"/chunks/{index}",
                        "An unknown chunk was ignored.")
        offset += length
        index += 1
    if json_bytes is None:
        raise InvalidAsset("JSON chunk is missing.")
    return strict_json(json_bytes), bin_length


class Checker:
    def __init__(self, path: Path, root: Path, doc: dict, bin_length: int | None,
                 report: AssetReport, limit: int):
        self.path, self.root, self.doc, self.bin = path, root, doc, bin_length
        self.r, self.limit = report, limit
        self.arrays: dict[str, list] = {}
        for key in ARRAYS:
            items = doc.get(key, [])
            if not isinstance(items, list):
                self.r.error("INVALID_ARRAY", "/" + key, "Expected an array.")
                items = []
            if len(items) > MAX_ITEMS:
                self.r.error("ARRAY_LIMIT", "/" + key, "Array exceeds the preflight safety limit.")
                items = items[:MAX_ITEMS]
            self.arrays[key] = items
            self.r.stats[key] = len(items)

    def objects(self, key):
        for i, obj in enumerate(self.arrays[key]):
            loc = f"/{key}/{i}"
            if not isinstance(obj, dict):
                self.r.error("INVALID_OBJECT", loc, "Expected an object.")
                continue
            yield i, obj, loc

    def ref(self, value, target, loc, required=True):
        if value is None and not required:
            return None
        if not integer(value) or not 0 <= value < len(self.arrays[target]):
            self.r.error("INVALID_REFERENCE", loc, f"Expected an index in {target}.")
            return None
        obj = self.arrays[target][value]
        if not isinstance(obj, dict):
            self.r.error("INVALID_REFERENCE", loc, f"Referenced {target} entry is not an object.")
            return None
        return obj

    def optional_ref(self, obj, key, target, loc):
        # Absent optional references are permitted; an explicit JSON null is not.
        if key in obj:
            return self.ref(obj[key], target, loc)
        return None

    def safe_list(self, value, loc, required=False, nonempty=False):
        if value is None and not required:
            return []
        if not isinstance(value, list):
            self.r.error("INVALID_ARRAY", loc, "Expected an array.")
            return []
        if nonempty and not value:
            self.r.error("EMPTY_ARRAY", loc, "Expected a non-empty array.")
        if len(value) > MAX_ITEMS:
            self.r.error("ARRAY_LIMIT", loc, "Array exceeds the preflight safety limit.")
        return value[:MAX_ITEMS]

    def resource(self, uri, loc):
        if not isinstance(uri, str) or not uri:
            self.r.error("INVALID_URI", loc, "Expected a non-empty resource URI.")
            return None
        if uri.startswith("data:"):
            try:
                meta, data = uri.split(",", 1)
                if len(data) > self.limit * 2:
                    raise ValueError("Encoded data exceeds the limit")
                if meta.lower().endswith(";base64"):
                    decoded = base64.b64decode(unquote(data), validate=True)
                else:
                    from urllib.parse import unquote_to_bytes
                    decoded = unquote_to_bytes(data)
                if len(decoded) > self.limit:
                    raise ValueError("Decoded resource exceeds the limit")
                return len(decoded)
            except (ValueError, binascii.Error):
                self.r.error("INVALID_DATA_URI", loc, "The embedded resource is malformed or too large.")
                return None
        try:
            u = urlsplit(uri)
            if u.scheme or u.netloc or u.query or u.fragment:
                self.r.warn("UNRESOLVED_URI", loc,
                            "External/absolute/non-file URI was not fetched. Preflight is offline.")
                return None
            name = unquote(u.path)
            if not name or "\x00" in name:
                raise ValueError()
            if "\\" in name:
                self.r.warn("NON_PORTABLE_URI", loc, "Backslashes in resource paths are not portable.")
                name = name.replace("\\", "/")
            candidate = (self.path.parent / name).resolve()
            if not inside(candidate, self.root):
                self.r.error("RESOURCE_OUTSIDE_ROOT", loc, "Resource resolves outside the selected scan root.")
                return None
            if not candidate.is_file():
                self.r.error("MISSING_RESOURCE", loc, "Referenced local resource does not exist.")
                return None
            return candidate.stat().st_size
        except (OSError, RuntimeError, ValueError):
            self.r.error("INVALID_URI", loc, "Unable to resolve the local resource safely.")
            return None

    def check_buffers(self):
        for i, b, loc in self.objects("buffers"):
            size = b.get("byteLength")
            if not integer(size) or size <= 0:
                self.r.error("INVALID_BYTE_LENGTH", loc+"/byteLength", "Expected a positive byte length.")
                size = None
            if "uri" in b:
                actual = self.resource(b["uri"], loc+"/uri")
                if actual is not None and size is not None and actual < size:
                    self.r.error("BUFFER_TOO_SHORT", loc, "Resource is shorter than its declared byteLength.")
            elif i == 0 and self.bin is not None:
                if size is not None and (self.bin < size or self.bin > size + 3):
                    self.r.error("BIN_LENGTH_MISMATCH", loc, "BIN chunk does not match buffer length plus up to three padding bytes.")
            else:
                self.r.error("MISSING_BUFFER_DATA", loc, "No URI or associated GLB BIN data is available.")
        for _, v, loc in self.objects("bufferViews"):
            b = self.ref(v.get("buffer"), "buffers", loc+"/buffer")
            start, length = v.get("byteOffset", 0), v.get("byteLength")
            if not nonnegative(start) or not integer(length) or length <= 0:
                self.r.error("INVALID_BUFFER_VIEW_RANGE", loc, "Invalid offset or length.")
            elif b is not None and nonnegative(b.get("byteLength")) and start + length > b["byteLength"]:
                self.r.error("BUFFER_VIEW_OUT_OF_RANGE", loc, "The buffer view exceeds its declared buffer.")
            stride = v.get("byteStride")
            if stride is not None and (not integer(stride) or not 4 <= stride <= 252 or stride % 4):
                self.r.error("INVALID_BYTE_STRIDE", loc+"/byteStride", "Expected a multiple of four from 4 to 252.")

    def check_accessors(self):
        for _, a, loc in self.objects("accessors"):
            ct, ty, count = a.get("componentType"), a.get("type"), a.get("count")
            comp = COMPONENT_SIZE.get(ct) if integer(ct) else None
            shape = TYPE_COMPONENTS.get(ty) if isinstance(ty, str) else None
            if comp is None or shape is None or not integer(count) or count <= 0:
                self.r.error("INVALID_ACCESSOR_LAYOUT", loc, "Invalid componentType, type, or count.")
            bv = self.optional_ref(a, "bufferView", "bufferViews", loc+"/bufferView")
            offset = a.get("byteOffset", 0)
            if not nonnegative(offset):
                self.r.error("INVALID_ACCESSOR_OFFSET", loc+"/byteOffset", "Expected a non-negative integer.")
            if comp and shape and integer(count) and count > 0 and nonnegative(offset):
                cols, rows = shape
                column_bytes = rows * comp
                # Matrix columns are 4-byte aligned; the final column need not include trailing padding.
                col_stride = ((column_bytes+3)//4)*4 if cols > 1 else column_bytes
                logical_size = (cols-1)*col_stride + column_bytes
                packed_stride = cols*col_stride
                if offset % comp:
                    self.r.error("ACCESSOR_ALIGNMENT", loc+"/byteOffset", "Offset must align to component size.")
                if bv is not None:
                    stride = bv.get("byteStride", packed_stride)
                    if integer(stride) and stride >= logical_size and nonnegative(bv.get("byteLength")):
                        if offset+(count-1)*stride+logical_size > bv["byteLength"]:
                            self.r.error("ACCESSOR_OUT_OF_RANGE", loc, "Accessor elements extend beyond the buffer view.")
                    elif integer(stride) and stride < logical_size:
                        self.r.error("ACCESSOR_STRIDE_TOO_SMALL", loc, "Stride is smaller than one element.")
                    vo = bv.get("byteOffset", 0)
                    if nonnegative(vo) and (vo+offset)%comp:
                        self.r.error("ACCESSOR_ALIGNMENT", loc, "Absolute buffer offset is not component-aligned.")
            if "sparse" in a:
                sparse = a["sparse"]
                if not isinstance(sparse, dict):
                    self.r.error("INVALID_SPARSE", loc+"/sparse", "Expected an object.")
                    continue
                sc = sparse.get("count")
                if not integer(sc) or sc <= 0 or (integer(count) and sc > count):
                    self.r.error("INVALID_SPARSE_COUNT", loc+"/sparse/count", "Sparse count must be between one and accessor count.")
                for k in ("indices", "values"):
                    obj = sparse.get(k)
                    if not isinstance(obj, dict):
                        self.r.error("INVALID_SPARSE", loc+"/sparse/"+k, "Expected an object.")
                    else:
                        self.ref(obj.get("bufferView"), "bufferViews", loc+"/sparse/"+k+"/bufferView")
                self.r.warn("SPARSE_NOT_FULLY_CHECKED", loc, "Sparse payload contents are not decoded by this preflight.")

    def check_images_and_meshes(self):
        for _, im, loc in self.objects("images"):
            uri, view = "uri" in im, "bufferView" in im
            if uri == view:
                self.r.error("IMAGE_SOURCE", loc, "Image must declare exactly one URI or bufferView.")
            if uri:
                self.resource(im["uri"], loc+"/uri")
            if view:
                self.ref(im["bufferView"], "bufferViews", loc+"/bufferView")
                if not isinstance(im.get("mimeType"), str) or not im["mimeType"]:
                    self.r.error("IMAGE_MIME_TYPE", loc+"/mimeType", "Buffer-view image requires a MIME type.")
        for _, t, loc in self.objects("textures"):
            self.optional_ref(t, "sampler", "samplers", loc+"/sampler")
            if "source" in t:
                self.ref(t["source"], "images", loc+"/source")
            elif not t.get("extensions"):
                self.r.warn("TEXTURE_NO_SOURCE", loc, "No core or extension texture source was declared.")
        for _, mesh, loc in self.objects("meshes"):
            primitives = self.safe_list(mesh.get("primitives"), loc+"/primitives", True, True)
            for i, prim in enumerate(primitives):
                at = f"{loc}/primitives/{i}"
                if not isinstance(prim, dict):
                    self.r.error("INVALID_OBJECT", at, "Expected a primitive object.")
                    continue
                attributes = prim.get("attributes")
                if not isinstance(attributes, dict):
                    self.r.error("INVALID_ATTRIBUTES", at+"/attributes", "Expected attribute mapping.")
                else:
                    if "POSITION" not in attributes:
                        self.r.warn("MESH_WITHOUT_POSITION", at, "Primitive has no core POSITION attribute.")
                    counts=set()
                    for name, value in list(attributes.items())[:MAX_ITEMS]:
                        a=self.ref(value, "accessors", at+"/attributes/"+name)
                        if a is not None and integer(a.get("count")):
                            counts.add(a["count"])
                    if len(counts)>1:
                        self.r.error("ATTRIBUTE_COUNT_MISMATCH", at, "Primitive attributes have inconsistent vertex counts.")
                if "indices" in prim:
                    a=self.ref(prim["indices"], "accessors", at+"/indices")
                    if a is not None and (a.get("type")!="SCALAR" or a.get("componentType") not in (5121,5123,5125)):
                        self.r.error("INVALID_INDEX_ACCESSOR", at+"/indices", "Indices must use unsigned scalar components.")
                self.optional_ref(prim, "material", "materials", at+"/material")
                if "mode" in prim and (not integer(prim["mode"]) or not 0<=prim["mode"]<=6):
                    self.r.error("INVALID_PRIMITIVE_MODE", at+"/mode", "Expected a primitive mode from 0 to 6.")

    def check_materials(self):
        def texture_info(obj, key, loc):
            if key not in obj:
                return
            info = obj[key]
            at = loc + "/" + key
            if not isinstance(info, dict):
                self.r.error("INVALID_TEXTURE_INFO", at, "Expected a texture-info object.")
                return
            self.ref(info.get("index"), "textures", at + "/index")
            if "texCoord" in info and not nonnegative(info["texCoord"]):
                self.r.error("INVALID_TEXCOORD", at + "/texCoord", "Expected a non-negative integer.")
        for _, material, loc in self.objects("materials"):
            for key in ("normalTexture", "occlusionTexture", "emissiveTexture"):
                texture_info(material, key, loc)
            if "pbrMetallicRoughness" in material:
                pbr = material["pbrMetallicRoughness"]
                at = loc + "/pbrMetallicRoughness"
                if not isinstance(pbr, dict):
                    self.r.error("INVALID_PBR", at, "Expected a material PBR object.")
                else:
                    for key in ("baseColorTexture", "metallicRoughnessTexture"):
                        texture_info(pbr, key, at)

    def check_nodes(self):
        n = len(self.arrays["nodes"])
        parents: list[int | None] = [None]*n
        for i,node,loc in self.objects("nodes"):
            for key, target in (("mesh","meshes"),("skin","skins"),("camera","cameras")):
                self.optional_ref(node,key,target,loc+"/"+key)
            if "matrix" in node and any(k in node for k in ("translation","rotation","scale")):
                self.r.error("MIXED_TRANSFORMS",loc,"A node cannot define both matrix and TRS transforms.")
            for key, length in (("matrix", 16), ("translation", 3), ("rotation", 4), ("scale", 3)):
                if key in node:
                    value = node[key]
                    if (not isinstance(value, list) or len(value) != length or
                            not all(finite_number(v) for v in value)):
                        self.r.error("INVALID_NODE_TRANSFORM", loc+"/"+key,
                                     f"Expected {length} finite numeric values.")
            children = self.safe_list(node.get("children"),loc+"/children", required="children" in node, nonempty=True)
            seen = set()
            for j,c in enumerate(children):
                cloc=f"{loc}/children/{j}"
                if self.ref(c,"nodes",cloc) is None:
                    continue
                if c in seen:
                    self.r.error("DUPLICATE_CHILD",cloc,"A child appears more than once.")
                    continue
                seen.add(c)
                if parents[c] is not None and parents[c]!=i:
                    self.r.error("MULTIPLE_NODE_PARENTS",cloc,"Node has more than one parent.")
                elif parents[c] is None:
                    parents[c]=i
        # Functional parent graph: iterative, bounded, and visits each node only once.
        done=set()
        for start in range(n):
            cur=start; chain=[]; local=set()
            while cur is not None and cur not in done:
                if cur in local:
                    self.r.error("NODE_CYCLE",f"/nodes/{cur}","Node hierarchy contains a cycle.")
                    break
                chain.append(cur);local.add(cur);cur=parents[cur]
            done.update(chain)
        for _,scene,loc in self.objects("scenes"):
            roots = self.safe_list(scene.get("nodes"),loc+"/nodes", required="nodes" in scene, nonempty=True)
            seen = set()
            for j,v in enumerate(roots):
                at = f"{loc}/nodes/{j}"
                if self.ref(v,"nodes",at) is None:
                    continue
                if parents[v] is not None:
                    self.r.error("SCENE_NODE_NOT_ROOT", at, "Scene nodes must be roots of the node hierarchy.")
                if v in seen:
                    self.r.error("DUPLICATE_SCENE_NODE", at, "Scene root indices must be unique.")
                seen.add(v)
        self.optional_ref(self.doc,"scene","scenes","/scene")
        return parents

    def check_skins(self, parents):
        def chain(n):
            out=set()
            while n is not None and n not in out:
                out.add(n);n=parents[n]
            return out
        for _,s,loc in self.objects("skins"):
            joints=self.safe_list(s.get("joints"),loc+"/joints",True,True)
            if len(joints)>10_000:
                self.r.error("JOINT_LIMIT",loc+"/joints","Joint list exceeds the preflight safety limit.")
                continue
            valid=[]
            for j,v in enumerate(joints):
                if self.ref(v,"nodes",f"{loc}/joints/{j}") is not None:
                    valid.append(v)
            if len(set(valid))!=len(valid):
                self.r.error("DUPLICATE_JOINT",loc+"/joints","Joint indices must be unique.")
            skeleton=s.get("skeleton")
            if "skeleton" in s:
                self.ref(skeleton,"nodes",loc+"/skeleton")
            if valid:
                # Start with one ancestry set and intersect; stop if disjoint.
                common=chain(valid[0])
                # Protect worst-case hostile graphs; report incomplete rather than guessing.
                if len(valid)*len(parents)>20_000_000:
                    self.r.warn("JOINT_CHECK_LIMIT",loc,"Hierarchy ancestry check skipped due to size.")
                    common=None
                else:
                    for j in valid[1:]:
                        common.intersection_update(chain(j))
                        if not common:break
                if common is not None:
                    if not common:
                        self.r.error("SKIN_NO_COMMON_ROOT",loc,"Joint nodes do not share an ancestor.")
                    if integer(skeleton) and 0<=skeleton<len(parents) and skeleton not in common:
                        self.r.error("SKIN_SKELETON_INVALID",loc+"/skeleton",
                                     "Skeleton is not an ancestor of every joint. Check the rig root in the source model.")
            if "inverseBindMatrices" in s:
                a=self.ref(s["inverseBindMatrices"],"accessors",loc+"/inverseBindMatrices")
                if a is not None:
                    if a.get("type")!="MAT4" or a.get("componentType")!=5126:
                        self.r.error("INVALID_BIND_MATRIX_LAYOUT",loc,"Inverse bind matrices must use FLOAT MAT4.")
                    if integer(a.get("count")) and a["count"]<len(joints):
                        self.r.error("TOO_FEW_BIND_MATRICES",loc,"Fewer inverse bind matrices than joints.")

    def check_animations(self):
        for _,anim,loc in self.objects("animations"):
            samplers=self.safe_list(anim.get("samplers"),loc+"/samplers",True,True)
            for i,s in enumerate(samplers):
                at=f"{loc}/samplers/{i}"
                if not isinstance(s,dict):
                    self.r.error("INVALID_OBJECT",at,"Expected an animation sampler object.");continue
                a=self.ref(s.get("input"),"accessors",at+"/input")
                self.ref(s.get("output"),"accessors",at+"/output")
                if a is not None and (a.get("type")!="SCALAR" or a.get("componentType")!=5126):
                    self.r.error("INVALID_ANIMATION_TIME_ACCESSOR",at+"/input","Animation times must use FLOAT SCALAR.")
                if s.get("interpolation","LINEAR") not in ("LINEAR","STEP","CUBICSPLINE"):
                    self.r.error("INVALID_INTERPOLATION",at+"/interpolation","Unexpected core interpolation.")
            channels=self.safe_list(anim.get("channels"),loc+"/channels",True,True)
            for i,c in enumerate(channels):
                at=f"{loc}/channels/{i}"
                if not isinstance(c,dict):
                    self.r.error("INVALID_OBJECT",at,"Expected a channel object.");continue
                idx=c.get("sampler")
                if not integer(idx) or not 0<=idx<len(samplers) or not isinstance(samplers[idx],dict):
                    self.r.error("INVALID_ANIMATION_SAMPLER",at+"/sampler","Channel references an invalid sampler.")
                target=c.get("target")
                if not isinstance(target,dict):
                    self.r.error("INVALID_ANIMATION_TARGET",at+"/target","Expected a target object.");continue
                self.optional_ref(target,"node","nodes",at+"/target/node")
                if target.get("path") not in ("translation","rotation","scale","weights") and not target.get("extensions"):
                    self.r.warn("UNKNOWN_ANIMATION_PATH",at+"/target/path","Target path is not a supported core path.")

    def run(self):
        asset=self.doc.get("asset")
        if not isinstance(asset,dict) or asset.get("version")!="2.0":
            self.r.error("UNSUPPORTED_ASSET_VERSION","/asset/version","Expected glTF asset version 2.0.")
        if self.doc.get("extensionsRequired"):
            self.r.warn("EXTENSIONS_NOT_VALIDATED","/extensionsRequired","Extension semantics and compressed payloads require a dedicated validator.")
        self.check_buffers()
        self.check_accessors()
        self.check_images_and_meshes()
        self.check_materials()
        self.check_skins(self.check_nodes())
        self.check_animations()


def scan_asset(path: Path, root: Path|None=None, limit=DEFAULT_MAX_BYTES):
    path=Path(path).absolute()
    root=Path(root or path.parent).resolve()
    try:
        label=path.relative_to(root).as_posix()
    except ValueError:
        label=path.name
    report=AssetReport(label)
    try:
        resolved=path.resolve()
        if not inside(resolved,root):
            raise InvalidAsset("Asset resolves outside the selected scan root.")
        if not resolved.is_file():
            raise InvalidAsset("Asset is not a readable file.")
        if path.suffix.lower() not in (".gltf",".glb"):
            raise InvalidAsset("Expected a .gltf or .glb asset.")
        report.stats["bytes"]=resolved.stat().st_size
        doc,bin_length=read_asset(path,limit,report)
        Checker(resolved,root,doc,bin_length,report,limit).run()
    except (InvalidAsset,OSError,RuntimeError,ValueError,TypeError,OverflowError,RecursionError) as exc:
        report.error("ASSET_UNREADABLE","/",str(exc)[:230])
    return report


def scan(path: Path,limit=DEFAULT_MAX_BYTES):
    path=Path(path).resolve()
    if path.is_file():
        return [scan_asset(path,path.parent,limit)]
    if not path.is_dir():
        raise ValueError("Select an existing .gltf/.glb file or a directory.")
    reports=[]
    for base,dirs,files in os.walk(path,followlinks=False):
        dirs[:]=sorted(d for d in dirs if not d.startswith(".") and d not in ("node_modules","Library","Temp"))
        for file in sorted(files):
            p=Path(base)/file
            if p.suffix.lower() in (".gltf",".glb"):
                reports.append(scan_asset(p,path,limit))
    return reports


def summary(reports):
    return {"tool":"Game Asset Preflight","version":VERSION,
            "summary":{"assets":len(reports),"errors":sum(r.errors for r in reports),
                       "warnings":sum(r.warnings for r in reports)},
            "assets":[r.to_dict() for r in reports]}


def html_report(reports):
    s=summary(reports)["summary"]
    rows=[]
    for r in reports:
        findings="".join(f'<tr><td class="{f.severity}">{html.escape(f.severity)}</td><td>{html.escape(f.code)}</td><td><code>{html.escape(f.location)}</code></td><td>{html.escape(f.message)}</td></tr>' for f in r.findings)
        if not findings:findings='<tr><td colspan="4">No covered issues found.</td></tr>'
        omitted=f'<p>{r.omitted_findings} additional findings omitted from display.</p>' if r.omitted_findings else ""
        rows.append(f'<section><h2>{html.escape(r.asset)}</h2><p>{r.errors} errors · {r.warnings} warnings</p>{omitted}<div class="scroll"><table><thead><tr><th>Level</th><th>Code</th><th>Location</th><th>Finding</th></tr></thead><tbody>{findings}</tbody></table></div></section>')
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Game Asset Preflight Report</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f2f5f7;color:#1b2736;font:15px/1.5 system-ui,sans-serif}}main{{max-width:1100px;margin:auto;padding:28px}}header{{padding:14px 0 20px}}h1{{font-size:30px;letter-spacing:-.7px;margin:0}}h2{{font-size:18px;overflow-wrap:anywhere}}p{{color:#536274}}.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}.stat,section{{background:#fff;border:1px solid #dfe5ec;padding:16px;border-radius:12px}}.stat strong{{font-size:30px;display:block}}section{{margin-top:16px}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{border-top:1px solid #e3e7ec;padding:9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}}th{{color:#516070}}code{{font-size:12px}}.error{{color:#b1242a;font-weight:700}}.warning{{color:#9a6400;font-weight:700}}.scroll{{overflow:auto}}footer{{padding:15px 0;color:#586776;font-size:12px}}@media(max-width:600px){{main{{padding:12px}}.stat{{padding:10px}}.stat strong{{font-size:24px}}table{{min-width:560px}}}}
    </style><main><header><h1>Game Asset Preflight</h1><p>Read-only glTF/GLB scan · v{VERSION}</p></header><div class="stats"><div class="stat"><strong>{s['assets']}</strong>Assets</div><div class="stat"><strong class="error">{s['errors']}</strong>Errors</div><div class="stat"><strong class="warning">{s['warnings']}</strong>Warnings</div></div>{''.join(rows) if rows else '<section>No glTF/GLB assets found.</section>'}<footer>Limited preflight, not full glTF conformance certification. Use the Khronos glTF Validator and test imports in your target engine. Source assets were not modified.</footer></main></html>'''


def main(argv=None):
    parser=argparse.ArgumentParser(description="Offline, read-only glTF/GLB asset checks.")
    parser.add_argument("path",type=Path,help="A .glb/.gltf file or project folder")
    parser.add_argument("--json",dest="json_path",type=Path,help="Write JSON report to a new file")
    parser.add_argument("--html",dest="html_path",type=Path,help="Write offline HTML report to a new file")
    parser.add_argument("--max-mib",type=int,default=128,help="Maximum input file size in MiB (1-1024)")
    parser.add_argument("--strict",action="store_true",help="Warnings also cause exit code 1")
    parser.add_argument("--version",action="version",version=VERSION)
    args=parser.parse_args(argv)
    if not 1<=args.max_mib<=1024:
        parser.error("--max-mib must be between 1 and 1024")
    try:
        for output in (args.json_path,args.html_path):
            if output is not None and (output.exists() or output.suffix.lower() not in (".json",".html")):
                raise ValueError("Output must be a new .json or .html file; existing files are not overwritten.")
        if args.json_path and args.json_path.suffix.lower()!=".json" or args.html_path and args.html_path.suffix.lower()!=".html":
            raise ValueError("Output extensions must match the selected report format.")
        reports=scan(args.path,args.max_mib*1024*1024)
        for r in reports:
            print(f"{r.asset}: {r.errors} error(s), {r.warnings} warning(s)")
            for f in r.findings:
                msg=f"  {f.severity.upper()} {f.code} {f.location}: {f.message}"
                print(msg.encode("utf-8","backslashreplace").decode("utf-8"))
        totals=summary(reports)["summary"]
        print(f"Scanned {totals['assets']} asset(s): {totals['errors']} error(s), {totals['warnings']} warning(s).")
        if args.json_path:
            with args.json_path.open("x",encoding="utf-8") as f:json.dump(summary(reports),f,indent=2,ensure_ascii=False)
        if args.html_path:
            with args.html_path.open("x",encoding="utf-8") as f:f.write(html_report(reports))
        if not reports:return 2
        return int(bool(totals["errors"] or args.strict and totals["warnings"]))
    except (OSError,ValueError,RuntimeError) as e:
        print("Error: "+str(e),file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
