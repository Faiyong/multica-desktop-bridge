"""Unit tests for project discovery, switching, and routing logic."""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


server = _load_module("bridge_server", REPO_ROOT / "sidecar" / "server.py")
shim = _load_module("bridge_shim", REPO_ROOT / "sidecar" / "agy-desktop-shim.py")

from adapters.base import ProjectInfo, RunRequest  # noqa: E402


class TestProjectDiscoveryAndResolution(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.projects_dir = self.tmp_path / "projects"
        self.projects_dir.mkdir(parents=True)
        self.cfg_path = self.tmp_path / "bridge_config.json"

        # Register sample projects (non-sidecar + sidecar)
        (self.projects_dir / "p-alpha.json").write_text(
            json.dumps(
                {
                    "id": "proj-alpha-id",
                    "name": "AlphaApp",
                    "projectResources": {
                        "resources": [
                            {"folderUri": "file:///d%3A/Code/AlphaApp"}
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        (self.projects_dir / "p-beta.json").write_text(
            json.dumps(
                {
                    "id": "proj-beta-id",
                    "name": "BetaServer",
                    "projectResources": {
                        "resources": [
                            {
                                "gitFolder": {
                                    "folderUri": "file:///d%3A/Code/%E9%A1%B9%E7%9B%AE/BetaServer"
                                }
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        (self.projects_dir / "p-sidecar.json").write_text(
            json.dumps(
                {
                    "id": "proj-sidecar-id",
                    "name": "BridgeHost",
                    "projectResources": {
                        "resources": [
                            {"folderUri": "file:///d%3A/Code/BridgeHost"}
                        ]
                    },
                    "sidecar": {"sidecarId": "multica-bridge"},
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_file_uri_to_path_windows_and_unicode(self) -> None:
        res = server.file_uri_to_path(
            "file:///d%3A/Code/%E9%A1%B9%E7%9B%AE/BetaServer"
        )
        self.assertTrue(res.endswith("BetaServer"))
        self.assertIn("项目", res)
        self.assertFalse(res.startswith("/d:"))

        posix = server.file_uri_to_path("file:///home/dev/repo")
        self.assertEqual(posix, os.path.normpath("/home/dev/repo"))

    def test_list_desktop_projects_sorts_non_sidecar_first(self) -> None:
        projects = server.list_desktop_projects(self.projects_dir)
        self.assertEqual([p["id"] for p in projects], ["proj-alpha-id", "proj-beta-id", "proj-sidecar-id"])
        self.assertFalse(projects[0]["is_sidecar"])
        self.assertTrue(projects[2]["is_sidecar"])
        self.assertEqual(len(projects[1]["folders"]), 1)
        self.assertIn("项目", projects[1]["folders"][0])

    def test_resolution_priority_explicit_then_cwd_then_workspace_then_default(self) -> None:
        projects = server.list_desktop_projects(self.projects_dir)
        cfg = {
            "default_project_id": "proj-alpha-id",
            "default_cwd": "",
            "cwd_mode": "daemon",
            "workspace_mappings": {
                "ws-1": {"project_id": "proj-beta-id", "cwd": ""},
            },
        }

        # 1. Explicit project overrides workspace mapping & default
        pid, name, eff_cwd, pdir = server.resolve_project_and_cwd(
            req_project="BetaServer",
            req_cwd=r"C:\multica_workspaces\task-1\workdir",
            req_cwd_mode="project",
            multica_ctx={},
            projects=projects,
            cfg=cfg,
            env_project_id="proj-sidecar-id",
        )
        self.assertEqual(pid, "proj-beta-id")
        self.assertEqual(name, "BetaServer")
        self.assertIn("BetaServer", eff_cwd)
        self.assertEqual(eff_cwd, pdir)

        # 2. req_cwd matching a registered project folder selects that project
        beta_folder = projects[1]["folders"][0]
        sub_cwd = os.path.join(beta_folder, "sub")
        pid, name, eff_cwd, _ = server.resolve_project_and_cwd(
            req_project="",
            req_cwd=sub_cwd,
            req_cwd_mode="daemon",
            multica_ctx={},
            projects=projects,
            cfg=cfg,
            env_project_id="proj-sidecar-id",
        )
        self.assertEqual(pid, "proj-beta-id")
        self.assertEqual(eff_cwd, os.path.normpath(sub_cwd))

        # 3. Multica workspace mapping applies when cwd is a generic Multica workdir
        pid, _, eff_cwd, pdir = server.resolve_project_and_cwd(
            req_project="",
            req_cwd=os.path.join(str(self.tmp_path), "task-9", "workdir"),
            req_cwd_mode="daemon",
            multica_ctx={"MULTICA_WORKSPACE_ID": "ws-1"},
            projects=projects,
            cfg=cfg,
            env_project_id="proj-sidecar-id",
        )
        self.assertEqual(pid, "proj-beta-id")
        self.assertIn("workdir", eff_cwd)
        self.assertIn("BetaServer", pdir)

        # 4. Default project applies when no workspace mapping matches
        pid, _, _, _ = server.resolve_project_and_cwd(
            req_project="",
            req_cwd=os.path.join(str(self.tmp_path), "other", "workdir"),
            req_cwd_mode="",
            multica_ctx={"MULTICA_WORKSPACE_ID": "ws-unknown"},
            projects=projects,
            cfg=cfg,
            env_project_id="proj-sidecar-id",
        )
        self.assertEqual(pid, "proj-alpha-id")

        # 5. Sidecar fallback applies when nothing is configured
        pid, _, _, _ = server.resolve_project_and_cwd(
            req_project="",
            req_cwd="",
            req_cwd_mode="",
            multica_ctx={},
            projects=projects,
            cfg={"default_project_id": "", "default_cwd": "", "cwd_mode": "daemon", "workspace_mappings": {}},
            env_project_id="proj-sidecar-id",
        )
        self.assertEqual(pid, "proj-sidecar-id")

    def test_build_prompt_shows_project_dir_when_different_from_cwd(self) -> None:
        text = server.build_prompt_with_cwd(
            "Fix bug",
            cwd="/tmp/multica/workdir",
            is_new=True,
            project_name="AlphaApp",
            project_dir="/code/AlphaApp",
        )
        self.assertIn("Antigravity Project: AlphaApp", text)
        self.assertIn("Project Directory: /code/AlphaApp", text)
        self.assertIn("Working Directory: /tmp/multica/workdir", text)

    def test_create_conversation_via_service_and_fallback(self) -> None:
        with mock.patch.object(
            server,
            "call_conversation_service",
            return_value={"conversation": {"id": "CONV-123"}},
        ) as m_call:
            cid, _ = server.run_agentapi_new_conversation(
                "hello", model="pro", title="Test", project_id="proj-alpha-id"
            )
            self.assertEqual(cid, "conv-123")
            first_call = m_call.call_args_list[0]
            self.assertEqual(first_call.args[0], "CreateConversation")
            self.assertEqual(first_call.args[1]["projectId"], "proj-alpha-id")
            self.assertEqual(first_call.args[1]["model"], "pro")

    def test_http_project_endpoints(self) -> None:
        token = "test-secret-token"
        with mock.patch.object(server, "PROJECTS_DIR", self.projects_dir), mock.patch.object(
            server, "BRIDGE_CONFIG_FILE", self.cfg_path
        ), mock.patch.dict(os.environ, {"ANTIGRAVITY_PROJECT_ID": "proj-sidecar-id"}, clear=False):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(token))
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

                conn.request("GET", "/v1/projects", headers=headers)
                r = conn.getresponse()
                data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(len(data["projects"]), 3)
                self.assertEqual(data["active_project_id"], "proj-sidecar-id")

                body = json.dumps({"project": "AlphaApp", "cwd_mode": "project"})
                conn.request("POST", "/v1/project", body=body, headers=headers)
                r = conn.getresponse()
                updated = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(updated["active_project_id"], "proj-alpha-id")
                self.assertEqual(updated["cwd_mode"], "project")

                # Clear back to sidecar fallback
                body = json.dumps({"clear": True})
                conn.request("POST", "/v1/project", body=body, headers=headers)
                r = conn.getresponse()
                cleared = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(cleared["active_project_id"], "proj-sidecar-id")

                # Unknown project name returns 404
                body = json.dumps({"project": "DoesNotExist"})
                conn.request("POST", "/v1/project", body=body, headers=headers)
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 404)
                conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_shim_parse_project_args_and_contract(self) -> None:
        opts = shim.parse_args(
            ["--project", "AlphaApp", "--cwd", "/tmp/w", "--cwd-mode", "project", "-p", "hi"]
        )
        self.assertEqual(opts["project"], "AlphaApp")
        self.assertEqual(opts["cwd"], "/tmp/w")
        self.assertEqual(opts["cwd_mode"], "project")
        self.assertEqual(opts["prompt"], "hi")

        opts_sub = shim.parse_args(["use-project", "BetaServer", "--workspace", "ws-2"])
        self.assertEqual(opts_sub["subcommand"], "use-project")
        self.assertEqual(opts_sub["workspace_id"], "ws-2")
        self.assertEqual(opts_sub["positionals"], ["BetaServer"])

        opts_clear = shim.parse_args(["use-project", "--clear"])
        self.assertEqual(opts_clear["subcommand"], "use-project")
        self.assertTrue(opts_clear["clear"])

        req = RunRequest.from_dict({"prompt": "go", "project": "proj-1", "cwd_mode": "project"})
        self.assertEqual(req.project_id, "proj-1")
        self.assertEqual(req.cwd_mode, "project")
        self.assertEqual(ProjectInfo(id="p1", name="P1", folders=["/a"]).to_dict()["id"], "p1")


if __name__ == "__main__":
    unittest.main()
