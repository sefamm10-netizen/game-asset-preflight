import base64
import copy
import json
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import asset_preflight as ap

ROOT=Path(__file__).resolve().parents[1]

def model():
    data=b"\0"*36
    return {"asset":{"version":"2.0"},"buffers":[{"byteLength":36,"uri":"data:application/octet-stream;base64,"+base64.b64encode(data).decode()}],
            "bufferViews":[{"buffer":0,"byteLength":36}],"accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3"}],
            "meshes":[{"primitives":[{"attributes":{"POSITION":0}}]}],"nodes":[{"mesh":0}],"scenes":[{"nodes":[0]}],"scene":0}

def glb(d,bin_=None):
    j=json.dumps(d,separators=(",",":")).encode()
    j+=b" "*((-len(j))%4)
    chunks=struct.pack("<I4s",len(j),b"JSON")+j
    if bin_ is not None:
        bin_+=b"\x00"*((-len(bin_))%4)
        chunks+=struct.pack("<I4s",len(bin_),b"BIN\x00")+bin_
    return struct.pack("<4sII",b"glTF",2,12+len(chunks))+chunks

class TestPreflight(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
    def tearDown(self):
        self.temp.cleanup()
    def write(self,d,name="sample.gltf"):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(d),encoding="utf-8")
        return p
    def check(self,d):
        return ap.scan_asset(self.write(d))
    def has(self,r,code):
        self.assertIn(code,[f.code for f in r.findings])
    def test_valid_gltf(self):
        r=self.check(model());self.assertEqual((r.errors,r.warnings),(0,0))
    def test_valid_glb(self):
        d=model();d["buffers"][0].pop("uri");p=self.root/"valid.glb";p.write_bytes(glb(d,b"\0"*36))
        self.assertEqual(ap.scan_asset(p).errors,0)
    def test_glb_allowed_padding(self):
        d={"asset":{"version":"2.0"},"buffers":[{"byteLength":5}]}
        p=self.root/"pad.glb";p.write_bytes(glb(d,b"12345"));self.assertEqual(ap.scan_asset(p).errors,0)
    def test_glb_length_mismatch(self):
        d=model();p=self.root/"bad.glb";x=bytearray(glb(d));struct.pack_into("<I",x,8,7);p.write_bytes(x)
        self.has(ap.scan_asset(p),"ASSET_UNREADABLE")
    def test_glb_short_chunk(self):
        p=self.root/"bad.glb";p.write_bytes(struct.pack("<4sII",b"glTF",2,20)+struct.pack("<I4s",100,b"JSON"))
        self.has(ap.scan_asset(p),"ASSET_UNREADABLE")
    def test_bin_short(self):
        d=model();d["buffers"][0].pop("uri");p=self.root/"bad.glb";p.write_bytes(glb(d,b"1234"))
        self.has(ap.scan_asset(p),"BIN_LENGTH_MISMATCH")
    def test_bad_json(self):
        p=self.root/"bad.gltf";p.write_bytes(b'{"asset":');self.has(ap.scan_asset(p),"ASSET_UNREADABLE")
    def test_duplicate_json_key(self):
        p=self.root/"bad.gltf";p.write_text('{"asset":{"version":"2.0","version":"2.0"}}')
        self.has(ap.scan_asset(p),"ASSET_UNREADABLE")
    def test_non_object(self):
        self.has(self.check([]),"ASSET_UNREADABLE")
    def test_input_size_limit(self):
        p=self.write(model());self.has(ap.scan_asset(p,limit=10),"ASSET_UNREADABLE")
    def test_missing_local_texture(self):
        d=model();d["images"]=[{"uri":"textures/missing.png"}];self.has(self.check(d),"MISSING_RESOURCE")
    def test_local_texture(self):
        d=model();(self.root/"texture x.png").write_bytes(b"test");d["images"]=[{"uri":"texture%20x.png"}]
        self.assertEqual(self.check(d).errors,0) # existence only, not image decoding
    def test_data_uri_malformed(self):
        d=model();d["buffers"][0]["uri"]="data:application/octet-stream;base64,%%";self.has(self.check(d),"INVALID_DATA_URI")
    def test_buffer_size(self):
        d=model();d["buffers"][0]["byteLength"]=999;self.has(self.check(d),"BUFFER_TOO_SHORT")
    def test_path_escape(self):
        d=model();d["images"]=[{"uri":"../outside.png"}];self.has(self.check(d),"RESOURCE_OUTSIDE_ROOT")
        d["images"]=[{"uri":"%2e%2e/outside.png"}];self.has(self.check(d),"RESOURCE_OUTSIDE_ROOT")
    def test_remote_not_fetched(self):
        d=model();d["images"]=[{"uri":"https://example.invalid/texture.png"}];r=self.check(d)
        self.has(r,"UNRESOLVED_URI");self.assertEqual(r.errors,0)
    def test_view_oob(self):
        d=model();d["bufferViews"][0]["byteOffset"]=12;self.has(self.check(d),"BUFFER_VIEW_OUT_OF_RANGE")
    def test_accessor_oob(self):
        d=model();d["accessors"][0]["count"]=4;self.has(self.check(d),"ACCESSOR_OUT_OF_RANGE")
    def test_invalid_ref(self):
        d=model();d["nodes"][0]["mesh"]=9;self.has(self.check(d),"INVALID_REFERENCE")
    def test_no_position(self):
        d=model();d["meshes"][0]["primitives"][0]["attributes"]={}
        self.has(self.check(d),"MESH_WITHOUT_POSITION")
    def test_node_cycle(self):
        d=model();d["nodes"]=[{"children":[1]},{"children":[0]}];self.has(self.check(d),"NODE_CYCLE")
    def test_duplicate_parents(self):
        d=model();d["nodes"]=[{"children":[2]},{"children":[2]},{}]
        self.has(self.check(d),"MULTIPLE_NODE_PARENTS")
    def test_skin_common_ancestor(self):
        d=model();d["nodes"]=[{"children":[1,2]},{},{}];d["skins"]=[{"joints":[1,2],"skeleton":0}]
        self.assertEqual(self.check(d).errors,0)
    def test_skin_bad_root(self):
        d=model();d["nodes"]=[{"children":[1,2]},{},{}];d["skins"]=[{"joints":[1,2],"skeleton":1}]
        self.has(self.check(d),"SKIN_SKELETON_INVALID")
    def test_disconnected_skin(self):
        d=model();d["nodes"]=[{},{}];d["skins"]=[{"joints":[0,1]}]
        self.has(self.check(d),"SKIN_NO_COMMON_ROOT")
    def test_duplicate_joint(self):
        d=model();d["skins"]=[{"joints":[0,0]}];self.has(self.check(d),"DUPLICATE_JOINT")
    def test_bad_inverse_bind_matrix(self):
        d=model();d["skins"]=[{"joints":[0],"inverseBindMatrices":0}]
        self.has(self.check(d),"INVALID_BIND_MATRIX_LAYOUT")
    def test_animation_refs(self):
        d=model();d["animations"]=[{"samplers":[{"input":0,"output":0}],"channels":[{"sampler":7,"target":{"node":5,"path":"translation"}}]}]
        r=self.check(d);self.has(r,"INVALID_ANIMATION_SAMPLER");self.has(r,"INVALID_ANIMATION_TIME_ACCESSOR");self.has(r,"INVALID_REFERENCE")
    def test_wrong_shapes_dont_crash(self):
        d=model();d["accessors"]=[{"componentType":[],"type":{},"count":[]}];d["nodes"]=[{"children":[[],{},-1,True]}]
        r=self.check(d);self.assertGreater(r.errors,0);self.assertNotIn("ASSET_UNREADABLE",[f.code for f in r.findings])
    def test_scan_tree_hidden_skipped(self):
        self.write(model(),"models/one.gltf");self.write(model(),"models/two.GLTF");self.write(model(),".git/no.gltf")
        self.assertEqual(len(ap.scan(self.root)),2)
    def test_html_report_escape(self):
        r=ap.AssetReport("<script>alert(1)</script>")
        r.warn("x","<img>","<script>alert(2)</script>")
        out=ap.html_report([r]);self.assertNotIn("<script>",out);self.assertIn("&lt;script&gt;",out)
    def test_cli_json_html_and_no_overwrite(self):
        p=self.write(model());j=self.root/"report.json";h=self.root/"report.html"
        b=[sys.executable,str(ROOT/"asset_preflight.py"),str(p),"--json",str(j),"--html",str(h)]
        run=subprocess.run(b,capture_output=True,text=True);self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(j.read_text())["summary"],{"assets":1,"errors":0,"warnings":0});self.assertTrue(h.exists())
        self.assertEqual(subprocess.run(b,capture_output=True).returncode,2)
    def test_cli_error_and_strict_and_empty(self):
        d=model();d["images"]=[{"uri":"https://example.invalid/a.png"}];p=self.write(d)
        base=[sys.executable,str(ROOT/"asset_preflight.py"),str(p)]
        self.assertEqual(subprocess.run(base,capture_output=True).returncode,0)
        self.assertEqual(subprocess.run(base+["--strict"],capture_output=True).returncode,1)
        p.unlink();self.assertEqual(subprocess.run([sys.executable,str(ROOT/"asset_preflight.py"),str(self.root)],capture_output=True).returncode,2)
    def test_scene_rejects_child_as_root(self):
        d=model();d["nodes"]=[{"children":[1]},{}];d["scenes"]=[{"nodes":[1]}]
        self.has(self.check(d), "SCENE_NODE_NOT_ROOT")
        d["scenes"]=[{"nodes":[0,0]}];self.has(self.check(d), "DUPLICATE_SCENE_NODE")
        d["scenes"]=[{"nodes":[0]}];self.assertEqual(self.check(d).errors,0)
    def test_scene_and_children_optional_arrays(self):
        d=model();d["nodes"][0]["children"]=None;self.has(self.check(d), "INVALID_ARRAY")
        d=model();d["scenes"][0]["nodes"]=None;self.has(self.check(d), "INVALID_ARRAY")
        d=model();d["scenes"]=[{}];self.assertEqual(self.check(d).errors,0)
    def test_explicit_null_optional_references(self):
        for path in ("mesh", "skin", "camera"):
            with self.subTest(path=path):
                d=model();d["nodes"][0][path]=None;self.has(self.check(d), "INVALID_REFERENCE")
        d=model();d["scene"]=None;self.has(self.check(d), "INVALID_REFERENCE")
        d=model();d["accessors"][0]["bufferView"]=None;self.has(self.check(d), "INVALID_REFERENCE")
        d=model();d["textures"]=[{"sampler":None}];self.has(self.check(d), "INVALID_REFERENCE")
        d=model();d["meshes"][0]["primitives"][0]["material"]=None;self.has(self.check(d), "INVALID_REFERENCE")
        d=model();d["animations"]=[{"samplers":[{"input":0,"output":0}],"channels":[{"sampler":0,"target":{"node":None,"path":"translation"}}]}];self.has(self.check(d), "INVALID_REFERENCE")
    def test_invalid_transforms(self):
        for key,bad in (("translation","bad"),("translation",[0,False,1]),("scale",[1,2]),("rotation",[0,0,0,None]),("matrix",[1]*15)):
            with self.subTest(key=key,bad=bad):
                d=model();d["nodes"][0][key]=bad;self.has(self.check(d), "INVALID_NODE_TRANSFORM")
    def test_valid_transforms(self):
        d=model();d["nodes"][0].update({"translation":[-1,2.5,0],"scale":[1,2,1],"rotation":[0,0,0,1]});self.assertEqual(self.check(d).errors,0)
        d=model();d["nodes"][0]["matrix"]=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1];self.assertEqual(self.check(d).errors,0)
    def test_nonfinite_json_exponent(self):
        p=self.root/"overflow.gltf";p.write_text('{"asset":{"version":"2.0"},"nodes":[{"translation":[1e500,0,0]}]}')
        self.has(ap.scan_asset(p), "ASSET_UNREADABLE")
    def test_material_texture_refs(self):
        for key in ("normalTexture","occlusionTexture","emissiveTexture","baseColorTexture","metallicRoughnessTexture"):
            with self.subTest(key=key):
                d=model();mat={key:{"index":999}};d["materials"]=[{"pbrMetallicRoughness":mat} if key in ("baseColorTexture","metallicRoughnessTexture") else mat];self.has(self.check(d),"INVALID_REFERENCE")
    def test_material_texture_shapes(self):
        d=model();d["materials"]=[{"normalTexture":None,"pbrMetallicRoughness":None}];r=self.check(d);self.has(r,"INVALID_TEXTURE_INFO");self.has(r,"INVALID_PBR")
        d=model();d["materials"]=[{"normalTexture":{"index":None,"texCoord":-1}}];r=self.check(d);self.has(r,"INVALID_REFERENCE");self.has(r,"INVALID_TEXCOORD")
    def test_valid_material_texture_refs(self):
        d=model();d["images"]=[{"uri":"data:image/png;base64,AA=="}];d["textures"]=[{"source":0}];d["materials"]=[{"pbrMetallicRoughness":{"baseColorTexture":{"index":0,"texCoord":0}},"normalTexture":{"index":0}}];d["meshes"][0]["primitives"][0]["material"]=0;self.assertEqual(self.check(d).errors,0)
    def test_nested_malformed_fuzz(self):
        rng=random.Random(286)
        values=[None,True,False,-5,0,1,999999999,0.5,"x",[],{},[None],{"x":None}]
        keys=["uri","buffer","byteLength","byteOffset","bufferView","componentType","type","count","children","skin","mesh","joints","target","samplers","channels","primitives","attributes","sparse","indices","source","translation","normalTexture","pbrMetallicRoughness","index"]
        for _ in range(2000):
            d={"asset":{"version":"2.0"}}
            for k in rng.sample(ap.ARRAYS,rng.randint(1,5)):
                nested=[dict(zip(rng.sample(keys,rng.randint(1,5)),rng.choices(values,k=5))) for _ in range(rng.randint(1,4))]
                d[k]=rng.choice(values+[nested])
            self.assertIsInstance(self.check(d),ap.AssetReport)
    def test_asset_not_modified(self):
        p=self.write(model());before=p.read_bytes();ap.scan_asset(p);self.assertEqual(p.read_bytes(),before)
    def test_malformed_fuzz(self):
        vals=[None,True,False,-99,0,1,"",{},[],["x"]]
        rng=random.Random(44)
        for _ in range(120):
            d=model()
            for a in rng.sample(list(ap.ARRAYS),3):
                d[a]=rng.choice(vals)
            r=self.check(d)
            self.assertIsInstance(r,ap.AssetReport)

if __name__=="__main__":unittest.main(verbosity=2)
