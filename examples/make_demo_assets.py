"""Generate synthetic fixtures, not assets from any existing game."""
import json
import struct
from pathlib import Path

p=Path(__file__).parent
vertices=struct.pack("<9f",0,0,0,1,0,0,0,1,0)
doc={"asset":{"version":"2.0","generator":"Game Asset Preflight synthetic example"},
     "buffers":[{"byteLength":len(vertices)}],"bufferViews":[{"buffer":0,"byteLength":len(vertices),"target":34962}],
     "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]}],
     "meshes":[{"primitives":[{"attributes":{"POSITION":0},"mode":4}]}],"nodes":[{"mesh":0}],
     "scenes":[{"nodes":[0]}],"scene":0}
raw=json.dumps(doc,separators=(",",":")).encode()
raw+=b" "*((-len(raw))%4)
chunks=struct.pack("<I4s",len(raw),b"JSON")+raw+struct.pack("<I4s",len(vertices),b"BIN\0")+vertices
(p/"triangle.glb").write_bytes(struct.pack("<4sII",b"glTF",2,12+len(chunks))+chunks)
bad={"asset":{"version":"2.0"},"nodes":[{"children":[1,2],"name":"Root"},{"name":"Joint A"},{"name":"Joint B"}],
     "skins":[{"skeleton":1,"joints":[1,2]}],"scenes":[{"nodes":[0]}],"scene":0}
(p/"invalid_rig.gltf").write_text(json.dumps(bad,indent=2),encoding="utf-8")
