"""
The proxy in front of every environment: infra/aws/server/Caddyfile, caddy.Dockerfile and deploy.sh.

Nothing here starts Caddy. The checks read the files, because what they pin is a property of the text that is easy
to lose in an edit: every host gets the body cap and the security headers, the public endpoints keep their rate
limits, the Caddy build stays pinned, and a failed deploy never prints container logs. One check is behavioural: it
runs deploy.sh's own `healthy` function against a fake `docker` whose `logs` would print a secret.
"""

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[3] / "infra" / "aws" / "server"
CADDYFILE = (SERVER / "Caddyfile").read_text()
DOCKERFILE = (SERVER / "caddy.Dockerfile").read_text()
DEPLOY = (SERVER / "deploy.sh").read_text()


def blocks(text: str) -> list[tuple[str, str]]:
    """The top-level `head { body }` blocks of Caddyfile text, comments removed. A `{placeholder}` balances itself."""
    found: list[tuple[str, str]] = []
    depth, head, body = 0, "", []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        opens, closes = line.count("{"), line.count("}")
        if depth == 0 and opens > closes:
            head, body = line.rstrip().removesuffix("{").strip(), []
        elif depth > 0 and depth + opens - closes <= 0:
            found.append((head, "\n".join(body)))
        elif depth > 0:
            body.append(line)
        depth += opens - closes
    return found


def top(name: str) -> str:
    return next(body for head, body in blocks(CADDYFILE) if head == name)


def zones(snippet: str) -> dict[str, str]:
    (rate_limit,) = [body for head, body in blocks(snippet) if head == "rate_limit"]
    return {head.removeprefix("zone ").strip(): body for head, body in blocks(rate_limit)}


def setting(zone: str, name: str) -> str:
    found = re.search(rf"^\s*{name}\s+(\S+)\s*$", zone, re.M)
    assert found is not None, f"{name} missing in\n{zone}"
    return found.group(1)


def per_minute(zone: str) -> float:
    window = setting(zone, "window")
    seconds = int(window[:-1]) * (60 if window.endswith("m") else 1)
    return int(setting(zone, "events")) * 60 / seconds


SITES = [(head, body) for head, body in blocks(CADDYFILE) if head and not head.startswith("(")]


# --- the Caddyfile ---------------------------------------------------------------------------------


def test_every_host_imports_the_api_or_the_web_snippet_for_its_environment():
    imports = []
    for head, body in SITES:
        found = re.fullmatch(r"\s*import (api|web) (\S+) (\S+)\s*", body)
        assert found is not None, head
        kind, upstream, env = found.groups()
        assert upstream == f"{kind}-{env}", head
        imports.append((kind, env))
    expected = [(kind, env) for env in ("dev", "preprod", "prod") for kind in ("api", "web")]
    assert sorted(imports) == sorted(expected)


def test_the_shared_snippet_caps_bodies_and_sets_the_security_headers():
    secure = top("(secure)")
    assert re.search(r"request_body\s*\{\s*max_size 2MB\s*\}", secure)
    assert re.search(r'Strict-Transport-Security\s+"max-age=31536000; includeSubDomains"', secure)
    assert re.search(r"X-Content-Type-Options\s+nosniff", secure)
    assert re.search(r"Referrer-Policy\s+\S+", secure)
    # What names the software goes, the upstream's `server: uvicorn` and `x-powered-by` included.
    assert re.search(r"^\s*-Server\s*$", secure, re.M)
    assert re.search(r"^\s*-X-Powered-By\s*$", secure, re.M)


@pytest.mark.parametrize("kind", ["(api)", "(web)"])
def test_api_and_web_use_the_shared_snippet_and_forward_the_connecting_address(kind: str):
    snippet = top(kind)
    assert re.search(r"^\s*import secure\s*$", snippet, re.M)
    # Replaced, never appended: the API (and the web server, for the sign-in limiter) believe this header.
    assert "header_up X-Forwarded-For {http.request.remote.host}" in snippet


def test_the_api_has_a_locked_down_content_security_policy():
    assert "Content-Security-Policy \"default-src 'none'; frame-ancestors 'none'\"" in top("(api)")


API_ZONES = {
    "session_start": ("method POST", "path /api/v1/sessions"),
    "session_traffic": ("path /api/v1/sessions/*",),
    "auth": ("path /api/v1/auth/*",),
    "invites": ("path /api/v1/invites/*",),
    "mcp": ("path /api/v1/mcp*",),
    "waitlist": ("path /api/v1/waitlist",),
    "webhook": ("path /api/v1/integrations/github/webhook",),
    "api_all": (),
}
WEB_ZONES = {
    "login": ("method POST", "path /login"),
    "google": ("path /api/auth/*",),
    "invite_pages": ("path /invite/*",),
    "web_all": ("not path /sdk/* /_next/static/*",),
}


@pytest.mark.parametrize(("kind", "expected"), [("(api)", API_ZONES), ("(web)", WEB_ZONES)])
def test_the_public_endpoints_have_a_rate_limit_per_client_address(
    kind: str, expected: dict[str, tuple[str, ...]]
):
    found = zones(top(kind))
    # Named per environment, so one environment's traffic never spends another's allowance.
    assert sorted(found) == sorted("{args[1]}_" + name for name in expected)
    for name, matchers in expected.items():
        zone = found["{args[1]}_" + name]
        assert setting(zone, "key") == "{http.request.remote.host}"
        assert re.fullmatch(r"\d+[sm]", setting(zone, "window"))
        for matcher in matchers:
            assert re.search(rf"^\s*{re.escape(matcher)}\s*$", zone, re.M), (name, matcher)
        if not matchers:
            assert "match" not in zone  # the backstop counts every request


def test_every_limit_is_a_small_count_because_the_module_keeps_a_timestamp_per_event_and_address():
    for kind in ("(api)", "(web)"):
        for name, zone in zones(top(kind)).items():
            assert 1 <= int(setting(zone, "events")) <= 200, name


def test_session_start_is_a_few_a_minute_and_the_backstop_is_the_loosest_api_limit():
    found = {name.split("_", 1)[1]: zone for name, zone in zones(top("(api)")).items()}
    assert per_minute(found["session_start"]) <= 20
    assert per_minute(found["api_all"]) == max(per_minute(zone) for zone in found.values())


# --- the image -------------------------------------------------------------------------------------


def test_the_caddy_build_is_pinned_and_gentle_on_a_small_machine():
    assert re.search(r"^ARG CADDY_VERSION=\d+\.\d+\.\d+$", DOCKERFILE, re.M)
    assert "caddy:${CADDY_VERSION}-builder" in DOCKERFILE
    assert "caddy:${CADDY_VERSION}-alpine" in DOCKERFILE
    assert 'xcaddy build "v${CADDY_VERSION}"' in DOCKERFILE
    assert re.search(r"--with github\.com/mholt/caddy-ratelimit@v\d+\.\d+\.\d+\b", DOCKERFILE)
    # One compile job and a memory ceiling for Go: the machine that builds it has 1 GB.
    assert re.search(r"^ENV GOFLAGS=-p=1 .*GOMEMLIMIT=\d+MiB", DOCKERFILE, re.M)


# --- deploy.sh -------------------------------------------------------------------------------------


def commands(script: str) -> list[str]:
    """The script's lines without comment lines and without trailing comments."""
    return [
        re.sub(r"\s+#\s.*$", "", line)
        for line in script.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def index_of(fragment: str) -> int:
    return next(i for i, line in enumerate(commands(DEPLOY)) if fragment in line)


def test_deploy_never_asks_docker_for_logs():
    for line in commands(DEPLOY):
        unquoted = re.sub(
            r'"[^"]*"', '""', line
        )  # a message may mention the command; running it is the problem
        assert not re.search(r"\bdocker\s+logs\b", unquoted), line


def test_the_proxy_is_built_and_checked_before_anything_else_is_done():
    build = index_of('docker build -q -t "$CADDY_IMAGE"')
    check = index_of("caddy validate --config /etc/caddy/Caddyfile")
    api_build = index_of('docker build -q -t "showbug-api:$ENV"')
    assert build < check < api_build
    # It is built only when the image is missing, and the tag is the hash of the Dockerfile.
    assert 'if ! docker image inspect "$CADDY_IMAGE"' in commands(DEPLOY)[build - 2]
    assert 'sha256sum "$SRC/server/caddy.Dockerfile"' in DEPLOY
    # A failure says so and stops, with nothing changed.
    assert "image build failed; nothing was changed" in DEPLOY
    assert "the new Caddyfile is not valid; nothing was changed" in DEPLOY
    # The Go toolchain image (over 1 GB) does not stay on a small disk, and is removed by name, which only untags.
    assert "reference=caddy:*-builder" in DEPLOY and 'docker rmi "$builder"' in DEPLOY


def test_the_live_caddyfile_is_replaced_only_by_a_file_that_was_checked():
    assert 'cp "$SRC/server/Caddyfile" /etc/showbug/caddy/Caddyfile.new' in DEPLOY
    assert "mv /etc/showbug/caddy/Caddyfile.new /etc/showbug/caddy/Caddyfile" in DEPLOY
    assert 'cp "$SRC/server/Caddyfile" /etc/showbug/caddy/Caddyfile\n' not in DEPLOY


def test_the_container_is_recreated_when_its_image_changes_and_rejoins_every_environment():
    lines = "\n".join(commands(DEPLOY))
    assert "{{.Config.Image}}" in lines and '!= "$CADDY_IMAGE"' in lines
    assert '"$CADDY_IMAGE" >/dev/null' in lines and "caddy:2-alpine" not in lines
    # A new container is on the network it was created with only, and one proxy serves all three environments.
    assert "for env in dev preprod prod" in lines
    assert 'docker network connect "showbug-$env" caddy' in lines


def test_a_failed_reload_fails_the_deploy_with_one_line():
    lines = commands(DEPLOY)
    at = next(i for i, line in enumerate(lines) if "caddy reload" in line)
    reload_and_handler = "\n".join(lines[at : at + 2])
    assert "2>&1" in lines[at] and "||" in reload_and_handler and "exit 1" in reload_and_handler
    assert "caddy: reload failed" in reload_and_handler


def test_the_proxy_gets_a_health_check_like_every_other_container():
    assert re.search(r"^healthy caddy wget .*:2019/config/", DEPLOY, re.M)


def test_nothing_prints_an_environment_file_or_trace_the_script():
    for line in commands(DEPLOY):
        assert not re.search(r"\bcat\s+\"?\$ETC/\S*\.env", line), line
        assert not re.search(r"\b(printenv|set -x|declare -p)\b", line), line


def run_healthy(
    tmp_path: Path, *, inspect_output: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """deploy.sh's `healthy` function against a fake docker (its `logs` would print a secret) and a quick `sleep`."""
    function = re.search(r"^healthy\(\) \{.*?^\}", DEPLOY, re.M | re.S)
    assert function is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "docker-calls"
    fakes = {
        "docker": (
            f'echo "$@" >> {calls}\n'
            'case "$1" in\n'
            "  exec) exit 1 ;;\n"
            f"  inspect) [ -n '{inspect_output}' ] || exit 1; printf '%s' '{inspect_output}' ;;\n"
            "  logs) echo 'SECRET-LOG-LINE mongodb+srv://user:hunter2@cluster.example' ;;\n"
            "esac\n"
        ),
        "sleep": "exit 0\n",
    }
    for name, body in fakes.items():
        path = bin_dir / name
        path.write_text(f"#!/bin/sh\n{body}")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    script = tmp_path / "healthy.sh"
    script.write_text(f"{function.group(0)}\nhealthy api-dev python -c pass\n")
    result = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        timeout=60,
        check=False,
    )
    return result, calls


def test_a_container_that_never_answers_is_reported_by_status_only(tmp_path: Path):
    state = "state=restarting health=unhealthy exit=137 restarts=4"
    result, calls = run_healthy(tmp_path, inspect_output=state)
    assert result.returncode == 1
    assert result.stdout.strip() == f"api-dev: NOT healthy ({state})"
    assert "logs" not in calls.read_text()
    assert "SECRET-LOG-LINE" not in result.stdout + result.stderr
    assert "hunter2" not in result.stdout + result.stderr


def test_a_container_that_does_not_exist_is_reported_without_logs(tmp_path: Path):
    result, calls = run_healthy(tmp_path, inspect_output="")
    assert result.returncode == 1
    assert result.stdout.strip() == "api-dev: NOT healthy (container not found)"
    assert "logs" not in calls.read_text()
