"""Offline deployment contracts; Docker Compose is required, no daemon is used."""

import json
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
BACKEND_SERVICES = {
    "discovery-server", "api-gateway", "identity-service", "catalog-service",
    "order-service", "payment-service", "promotion-service", "search-service",
    "media-service", "sync-service",
}
TEST_ENV = {
    "POSTGRES_PASSWORD": "compose-test-only",
    "REDIS_PASSWORD": "compose-test-only",
    "RABBITMQ_PASSWORD": "compose-test-only",
    "KAFKA_PASSWORD": "compose-test-only",
    "ELASTIC_PASSWORD": "compose-test-only",
    "GRAFANA_ADMIN_PASSWORD": "compose-test-only",
    "SEAWEEDFS_ADMIN_PASSWORD": "compose-test-only",
    "AWS_ACCESS_KEY_ID": "s3-test-only",
    "AWS_SECRET_ACCESS_KEY": "s3-test-only",
    "S3_PUBLIC_BASE_URL": "https://files.gearpc.example.test",
    "BACKEND_IMAGE_TAG": "sha-test",
    "AI_IMAGE_TAG": "sha-test",
    "WEB_IMAGE_TAG": "sha-test",
    "JWT_PRIVATE_KEY": "test-private-key",
    "JWT_PUBLIC_KEY": "test-public-key",
    "AI_DATABASE_URL": "postgresql+psycopg://postgres:test@postgres:5432/ai_db",
    "AI_HARDWARE_CATALOG_MAPPING": '{"version":"catalog-hardware-v1"}',
    "VNPAY_RETURN_URL": "https://gearpc.example.test/vi/payment/vnpay-return",
}


def render(profile=None, overrides=None):
    # Do not inherit developer secrets or read an ignored .env during validation.
    env = {key: os.environ[key] for key in ("PATH", "HOME", "DOCKER_CONFIG") if key in os.environ}
    env.update(TEST_ENV)
    env.update(overrides or {})
    command = ["docker", "compose", "--env-file", "/dev/null", "-f", str(ROOT / "compose.yaml")]
    if profile:
        command.extend(["--profile", profile])
    return subprocess.run(
        [*command, "config", "--format", "json"],
        env=env, capture_output=True, text=True, check=False,
    )


class ComposeContracts(unittest.TestCase):
    def test_gpt_key_is_independent_of_ollama(self):
        result = render("apps", {"AI_GPT_API_KEY": "test-gpt", "AI_OPENAI_API_KEY": "test-local"})
        self.assertEqual(result.returncode, 0, result.stderr)
        env = json.loads(result.stdout)["services"]["ai-service"]["environment"]
        self.assertEqual(env["AI_GPT_API_KEY"], "test-gpt")
        self.assertEqual(env["AI_OPENAI_API_KEY"], "test-local")

    def test_ai_request_timeout_uses_the_global_runtime_configuration(self):
        for expected, overrides in (("60", {}), ("90", {"AI_REQUEST_TIMEOUT_SECONDS": "90"})):
            with self.subTest(timeout=expected):
                result = render("apps", overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                services = json.loads(result.stdout)["services"]
                self.assertEqual(services["ai-service"]["environment"]["AI_REQUEST_TIMEOUT_SECONDS"], expected)

    def test_repository_has_one_compose_entrypoint(self):
        self.assertEqual(sorted(ROOT.rglob("compose.yaml")), [ROOT / "compose.yaml"])

    def config(self, profile=None):
        result = render(profile)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_server_contains_dependencies_not_applications(self):
        config = self.config()
        self.assertEqual(set(config["services"]), {
            "postgres", "redis", "rabbitmq", "kafka", "elasticsearch", "kafka-connect",
            "seaweedfs", "lgtm", "kafka-ui",
        })
        for service in self.config("*")["services"].values():
            self.assertNotIn("build", service)
            for port in service.get("ports", []):
                self.assertEqual(port["host_ip"], "127.0.0.1")
            for volume in service.get("volumes", []):
                if volume["type"] == "bind":
                    self.assertTrue(Path(volume["source"]).exists(), volume["source"])

    def test_seaweedfs_admin_and_s3_ports_are_local_and_persistent(self):
        config = self.config()
        seaweedfs = config["services"]["seaweedfs"]
        self.assertEqual(seaweedfs["image"], "chrislusf/seaweedfs:4.48")
        self.assertEqual(seaweedfs["environment"]["WEED_ADMIN_USER"], "admin")
        self.assertEqual(seaweedfs["environment"]["WEED_ADMIN_PASSWORD"], "compose-test-only")
        self.assertEqual(
            {(port["host_ip"], port["published"]) for port in seaweedfs["ports"]},
            {("127.0.0.1", "8333"), ("127.0.0.1", "12646")},
        )
        data_volume = seaweedfs["volumes"][0]
        self.assertEqual(data_volume["type"], "volume")
        self.assertEqual(data_volume["source"], "seaweedfs-data")
        self.assertEqual(config["volumes"]["seaweedfs-data"]["name"], "pcshop-infra-seaweedfs")

    def test_infra_only_does_not_require_application_secrets(self):
        result = render(overrides={
            "JWT_PRIVATE_KEY": "", "JWT_PUBLIC_KEY": "", "AI_DATABASE_URL": "",
            "AI_HARDWARE_CATALOG_MAPPING": "", "AI_OPENAI_API_KEY": "",
            "AWS_ACCESS_KEY_ID": "", "AWS_SECRET_ACCESS_KEY": "", "S3_PUBLIC_BASE_URL": "",
        })
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_kafka_ui_is_local_read_only_and_uses_internal_endpoints(self):
        ui = self.config()["services"]["kafka-ui"]
        self.assertEqual(ui["image"], "ghcr.io/kafbat/kafka-ui:v1.5.0")
        self.assertEqual(len(ui["ports"]), 1)
        self.assertEqual(ui["ports"][0]["host_ip"], "127.0.0.1")
        self.assertEqual(ui["ports"][0]["published"], "18080")
        self.assertEqual(ui["ports"][0]["target"], 8080)
        env = ui["environment"]
        self.assertEqual(env["KAFKA_CLUSTERS_0_BOOTSTRAPSERVERS"], "kafka:9092")
        self.assertEqual(env["KAFKA_CLUSTERS_0_KAFKACONNECT_0_ADDRESS"], "http://kafka-connect:8083")
        self.assertEqual(env["KAFKA_CLUSTERS_0_READONLY"], "true")
        self.assertEqual(env["DYNAMIC_CONFIG_ENABLED"], "false")
        self.assertEqual(ui["depends_on"]["kafka"]["condition"], "service_healthy")

    def test_connector_is_an_explicit_setup_step_without_checked_in_passwords(self):
        config = self.config("setup")
        self.assertIn("register-connector", config["services"])
        connector = json.loads((ROOT / "config/debezium/catalog-connector.json").read_text())
        self.assertNotIn("database.password", connector)
        self.assertEqual(len(connector["table.include.list"].split(",")), 5)

    def test_catalog_seed_is_an_explicit_database_and_s3_setup_job(self):
        seed = self.config("setup")["services"]["catalog-seed"]
        self.assertEqual(seed["command"], ["--seed-prod"])
        self.assertEqual(set(seed["depends_on"]), {"postgres", "seaweedfs"})
        self.assertEqual(seed["depends_on"]["postgres"]["condition"], "service_healthy")
        self.assertEqual(seed["depends_on"]["seaweedfs"]["condition"], "service_started")
        self.assertEqual(seed["restart"], "no")
        self.assertTrue(seed["healthcheck"]["disable"])
        self.assertNotIn("JWT_PRIVATE_KEY", seed["environment"])
        self.assertEqual(
            seed["environment"]["SEED_FILES"],
            "/seed/catalog_seed.json,/seed/pc_catalog_seed.json,/seed/gear_catalog_seed.json",
        )

    def test_s3_client_credentials_only_reach_seed_and_media(self):
        services = self.config("*")["services"]
        for name, service in services.items():
            env = service.get("environment", {})
            if name in {"catalog-seed", "media-service"}:
                self.assertEqual(env["S3_ENDPOINT"], "http://seaweedfs:8333")
                self.assertEqual(env["S3_BUCKET"], "pcshop-media")
                self.assertEqual(env["S3_REGION"], "us-east-1")
                self.assertEqual(env["S3_PUBLIC_BASE_URL"], "https://files.gearpc.example.test")
                self.assertEqual(env["AWS_ACCESS_KEY_ID"], "s3-test-only")
                self.assertEqual(env["AWS_SECRET_ACCESS_KEY"], "s3-test-only")
            else:
                self.assertNotIn("AWS_ACCESS_KEY_ID", env, name)
                self.assertNotIn("AWS_SECRET_ACCESS_KEY", env, name)
        self.assertEqual(services["media-service"]["environment"]["MEDIA_STORAGE_PROVIDER"], "S3")
        self.assertEqual(services["catalog-seed"]["environment"]["SEED_IMAGE_WORKERS"], "8")

    def test_credentials_are_required_and_authentication_is_enabled(self):
        config = self.config()["services"]
        self.assertEqual(config["elasticsearch"]["environment"]["xpack.security.enabled"], "true")
        self.assertIn("--requirepass", " ".join(config["redis"]["command"]))
        kafka = config["kafka"]["environment"]
        self.assertIn("EXTERNAL:SASL_PLAINTEXT", kafka["KAFKA_LISTENER_SECURITY_PROTOCOL_MAP"])
        for key in ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "KAFKA_PASSWORD", "ELASTIC_PASSWORD"):
            with self.subTest(key=key):
                self.assertNotEqual(render(overrides={key: ""}).returncode, 0)

    def test_kafka_advertises_reachable_external_address_and_keeps_data(self):
        config = self.config()
        env = config["services"]["kafka"]["environment"]
        self.assertIn("EXTERNAL://127.0.0.1:29092", env["KAFKA_ADVERTISED_LISTENERS"])
        self.assertEqual(env["KAFKA_LOG_DIRS"], "/var/lib/kafka/data")
        remote = json.loads(render(overrides={"KAFKA_ADVERTISED_HOST": "kafka.example.test"}).stdout)
        self.assertIn("EXTERNAL://kafka.example.test:29092", remote["services"]["kafka"]["environment"]["KAFKA_ADVERTISED_LISTENERS"])

    def test_apps_profile_adds_separate_ghcr_images_on_the_same_network(self):
        config = self.config("apps")
        server = self.config()
        apps = BACKEND_SERVICES | {"ai-service", "ai-migrate", "web-frontend"}
        self.assertEqual(set(config["services"]) - set(server["services"]), apps)
        self.assertEqual(config["networks"], server["networks"])
        for name in apps:
            service = config["services"][name]
            self.assertNotIn("build", service)
            self.assertTrue(service["image"].startswith("ghcr.io/pc-shopping-assistant-org/"))
            self.assertTrue(service["image"].endswith(":sha-test"))
            for port in service.get("ports", []):
                self.assertIn(name, {"api-gateway", "web-frontend"})
                self.assertEqual(port["host_ip"], "127.0.0.1")

    def test_application_endpoints_use_container_dns_not_localhost(self):
        services = self.config("apps")["services"]
        for name in BACKEND_SERVICES - {"discovery-server"}:
            env = services[name]["environment"]
            self.assertEqual(env["EUREKA_CLIENT_SERVICEURL_DEFAULTZONE"], "http://discovery-server:8761/eureka/")
            self.assertEqual(env["JWT_JWKS_URI"], "http://identity-service:8081/.well-known/jwks.json")
        self.assertEqual(services["sync-service"]["environment"]["SPRING_KAFKA_BOOTSTRAP_SERVERS"], "kafka:9092")
        self.assertEqual(services["search-service"]["environment"]["SPRING_DATA_REDIS_HOST"], "redis")
        self.assertEqual(services["web-frontend"]["environment"]["BACKEND_API_URL"], "http://api-gateway:8080")
        self.assertEqual(services["ai-service"]["environment"]["AI_BACKEND_API_URL"], "http://catalog-service:8082")
        self.assertEqual(services["ai-service"]["environment"]["AI_SEARCH_API_URL"], "http://search-service:8086")
        self.assertEqual(
            services["search-service"]["environment"]["EMBEDDING_API_URL"],
            "http://ai-service:8000/api/v1/embeddings",
        )
        self.assertEqual(
            services["sync-service"]["environment"]["EMBEDDING_API_URL"],
            "http://ai-service:8000/api/v1/embeddings",
        )
        self.assertEqual(
            services["ai-service"]["environment"]["AI_EMBEDDING_CACHE_DIR"],
            "/var/cache/ai-service/huggingface",
        )
        self.assertEqual(
            services["ai-service"]["environment"]["AI_EMBEDDING_PRELOAD_ON_STARTUP"],
            "true",
        )
        ai_volume = services["ai-service"]["volumes"][0]
        self.assertEqual(ai_volume["type"], "volume")
        self.assertEqual(ai_volume["source"], "ai-model-cache")
        self.assertEqual(ai_volume["target"], "/var/cache/ai-service/huggingface")

    def test_identity_has_explicit_signing_keys_and_ai_waits_for_migration(self):
        services = self.config("apps")["services"]
        self.assertEqual(services["identity-service"]["environment"]["JWT_ALLOW_DEV_KEY_GENERATION"], "false")
        self.assertEqual(services["ai-service"]["depends_on"]["ai-migrate"]["condition"], "service_completed_successfully")
        self.assertIn("alembic upgrade head", " ".join(services["ai-migrate"]["command"]))
        self.assertEqual(services["ai-migrate"]["depends_on"]["postgres"]["condition"], "service_healthy")

    def test_frontend_only_receives_its_allowlisted_runtime_configuration(self):
        services = self.config("apps")["services"]
        self.assertEqual(set(services["web-frontend"]["environment"]), {
            "BACKEND_API_URL", "AI_API_URL", "GOOGLE_CLIENT_ID",
        })
        self.assertEqual(services["identity-service"]["environment"]["JWT_PRIVATE_KEY"], "test-private-key")

    def test_grafana_agent_observability_dashboard_is_valid_and_low_cardinality(self):
        dashboard_path = ROOT / "config/grafana/dashboards/pcshop-ai-agent-observability.json"
        self.assertTrue(dashboard_path.is_file())
        dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
        self.assertEqual(dashboard["uid"], "pcshop-ai-agent-observability")
        var_names = {var["name"] for var in dashboard["templating"]["list"]}
        self.assertEqual(var_names, {"provider", "model", "operation"})
        exprs = [
            target["expr"]
            for panel in dashboard["panels"]
            for target in panel.get("targets", [])
            if "expr" in target
        ]
        joined = "\n".join(exprs)
        for metric in (
            "ai_llm_tokens_total",
            "ai_llm_tokens_per_call_bucket",
            "ai_agent_run_tokens_bucket",
            "ai_agent_run_peak_input_tokens_bucket",
            "ai_llm_context_utilization_ratio_bucket",
            "ai_llm_context_overflow_total",
            "ai_llm_repair_tokens_total",
            "ai_llm_usage_missing_total",
            "ai_llm_estimated_input_tokens_sum",
            "ai_llm_call_duration_ms_bucket",
            "ai_agent_run_model_calls_bucket",
        ):
            self.assertIn(metric, joined)
        for forbidden in ("run_id=", "conversation_id="):
            self.assertNotIn(forbidden, joined)


if __name__ == "__main__":
    unittest.main()
