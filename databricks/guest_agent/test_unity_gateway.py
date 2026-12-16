import json
import unittest
from unittest.mock import Mock

import httpx

from unity_gateway import gateway_client


class UnityGatewayTest(unittest.TestCase):
    def test_gateway_refreshes_auth_and_attributes_each_request(self):
        workspace = Mock()
        workspace.config.host = "https://workspace.example/"
        workspace.config.authenticate.side_effect = [
            {"Authorization": "Bearer first"},
            {"Authorization": "Bearer renewed"},
        ]
        requests = []

        def capture(request):
            requests.append(request)
            return httpx.Response(200, json={"data": [{"embedding": [0.25], "index": 0, "object": "embedding"}]})

        transport = httpx.MockTransport(capture)
        with gateway_client(workspace, "guest-agent", http_client=httpx.Client(transport=transport)) as client:
            for _ in range(2):
                client.embeddings.create(model="catalog.schema.hotel-knowledge-gte", input="pool hours")

        self.assertEqual([request.headers["Authorization"] for request in requests],
                         ["Bearer first", "Bearer renewed"])
        for request in requests:
            self.assertEqual(request.url.path, "/ai-gateway/mlflow/v1/embeddings")
            self.assertEqual(json.loads(request.content)["model"], "catalog.schema.hotel-knowledge-gte")
            self.assertEqual(json.loads(request.headers["Databricks-Ai-Gateway-Request-Tags"]),
                             {"project": "hotel", "component": "guest-agent"})
