import gzip
import io
import os
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

import nbtlib
from werkzeug.test import Client
from werkzeug.wrappers import Response


class ProjectImportTest(unittest.TestCase):
    def test_wide_structure_is_split_into_downloadable_tiles(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "MAPART_PROJECTS_DATA": folder,
            "MAPART_PROJECTS_MIN_FREE_GIB": "0",
            "MAPART_PROJECTS_SECURE": "0",
        }):
            from app import worker
            from wsgi import application

            self.addCleanup(worker.shutdown)
            client = Client(application, Response)
            with client.get("/mapart/") as page:
                self.assertEqual(page.status_code, 200)
            csrf = client.get("/mapart/api/session").json["csrf"]
            headers = {"X-CSRF-Token": csrf}
            create = client.post("/mapart/api/projects", json={
                "title": "Synthetic split", "login": "SplitAdmin", "password": "synthetic-test-password",
            }, headers=headers)
            self.assertEqual(create.status_code, 201)
            base = f"/mapart/api/projects/{create.json['id']}"

            structure = nbtlib.File({
                "size": nbtlib.List[nbtlib.Int]([256, 1, 1]),
                "palette": nbtlib.List[nbtlib.Compound]([nbtlib.Compound({
                    "Name": nbtlib.String("minecraft:oak_log"),
                    "Properties": nbtlib.Compound({"axis": nbtlib.String("x")}),
                })]),
                "blocks": nbtlib.List[nbtlib.Compound]([
                    nbtlib.Compound({"pos": nbtlib.List[nbtlib.Int]([x, 0, 0]), "state": nbtlib.Int(0)})
                    for x in (0, 255)
                ]),
            })
            raw, archive = io.BytesIO(), io.BytesIO()
            structure.write(raw)
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("mapart_0_0.nbt", raw.getvalue())
            archive.seek(0)
            upload = client.post(base + "/import", data={"archive": (archive, "wide.zip")}, headers=headers)
            self.assertEqual(upload.status_code, 202)
            for _ in range(100):
                payload = client.get(base).json
                if payload["job"]["status"] not in {"queued", "running"}:
                    break
                time.sleep(0.05)
            self.assertEqual(len(payload["maps"]), 2, payload["job"])
            self.assertEqual(sum(tile["block_count"] for tile in payload["maps"]), 2)
            for tile in payload["maps"]:
                with client.get(f"{base}/maps/{tile['id']}/source") as download:
                    self.assertEqual(download.status_code, 200)
                    nbt = nbtlib.File.parse(io.BytesIO(gzip.decompress(download.data)))
                self.assertLessEqual(int(nbt["size"][0]), 128)
                self.assertEqual(str(nbt["palette"][0]["Properties"]["axis"]), "x")
