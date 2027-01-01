"""The MCP transport may call only explicitly scoped HTTP endpoints."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import api_client


class MCPClientContract(unittest.TestCase):
    def test_endpoint_allowlist_rejects_arbitrary_routes_and_query_paths(self):
        with self.assertRaisesRegex(ValueError, "not supported"):
            api_client.call_api("GET", "/api/settings")
        with self.assertRaisesRegex(ValueError, "not supported"):
            api_client.call_api("GET", "/api/agent-data/recent?hours=999")

    def test_recent_query_uses_a_scoped_base_path(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): return False

        with patch.dict(api_client.os.environ, {"RESEEN_AGENT_TOKEN": "oma_test"}), \
             patch.object(api_client, "urlopen", return_value=Response()) as opened, \
             patch.object(api_client.json, "load", return_value={"captures": []}):
            result = api_client.call_api("GET", "/api/agent-data/recent",
                                         params={"hours": 2, "limit": 10})
        self.assertEqual(result, {"captures": []})
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url,
                         "http://127.0.0.1:47891/api/agent-data/recent?hours=2&limit=10")
        self.assertEqual(request.get_header("Authorization"), "Bearer oma_test")


if __name__ == "__main__":
    unittest.main()
