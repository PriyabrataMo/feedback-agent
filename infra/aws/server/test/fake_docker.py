"""
A small stateful stand-in for the docker CLI, for ../test-deploy.sh. It knows only what deploy.sh uses: images and
their tags, containers, networks, rename, exec, prune. Anything else exits 127, so a new docker call in deploy.sh
fails the test run instead of passing silently.

State lives in $FAKE_STATE/state.json and every call is appended to $FAKE_STATE/calls.log. What a test can script
through the environment:
  FAKE_FAIL            space separated: `name` (every exec on that container fails), `name@image-id` (only while it runs
                       that image), `route:host` (Caddy cannot reach that name)
  FAKE_BUILD_FAIL      a tag prefix whose `docker build` fails
  FAKE_MIGRATE_FAIL    the migration helper (`docker run --rm ... python -c`) fails
  FAKE_CADDY_INVALID   `caddy validate` fails
  FAKE_LOAD_FAIL       `docker load` fails (a truncated tarball)
"""

import hashlib
import json
import os
import re
import shlex
import sys

STATE_DIR = os.environ["FAKE_STATE"]
STATE_FILE = os.path.join(STATE_DIR, "state.json")
CALLS = os.path.join(STATE_DIR, "calls.log")

VALUE_FLAGS = {
    "--name", "--restart", "--network", "--memory", "--env-file", "-v", "-e", "--label", "-p",
    "--stop-timeout", "--health-cmd", "--health-interval", "--health-retries", "--log-driver", "--log-opt",
}  # fmt: skip
BOOL_FLAGS = {"-d", "--rm"}


def die(message, code=1):
    print(message, file=sys.stderr)
    sys.exit(code)


def load():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"networks": [], "images": {}, "containers": {}, "seq": 0}


def save(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def hash_dir(path):
    h = hashlib.sha256()
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            h.update(os.path.relpath(full, path).encode())
            with open(full, "rb") as f:
                h.update(f.read())
    return "sha256:" + h.hexdigest()


def web_id(content):
    return "sha256:" + hashlib.sha256(content.encode()).hexdigest()


# --- images -----------------------------------------------------------------------------------------------


def resolve(state, ref):
    """An image id from a tag or an id; None when there is no such image."""
    for image_id, image in state["images"].items():
        if ref in image["tags"]:
            return image_id
    return ref if ref in state["images"] else None


def set_tag(state, tag, image_id):
    for image in state["images"].values():
        if tag in image["tags"]:
            image["tags"].remove(tag)
    state["images"].setdefault(image_id, {"tags": []})["tags"].append(tag)


def in_use(state, image_id):
    return any(c["image"] == image_id for c in state["containers"].values())


def drop_if_dangling(state, image_id):
    if not state["images"][image_id]["tags"] and not in_use(state, image_id):
        del state["images"][image_id]


def h_image(state, a):
    sub, rest = a[0], a[1:]
    if sub == "inspect":
        fmt = None
        if "--format" in rest:
            fmt = rest[rest.index("--format") + 1]
        ref = rest[-1]
        image_id = resolve(state, ref)
        if image_id is None:
            die(f"Error response from daemon: No such image: {ref}")
        print(image_id if fmt else "[]")
        return 0
    if sub == "prune":  # dangling only: no tag, no container
        for image_id in [
            i for i, im in state["images"].items() if not im["tags"] and not in_use(state, i)
        ]:
            del state["images"][image_id]
        return 0
    if sub == "ls":
        return 0
    die(f"fake docker: unsupported: image {sub}", 127)


def h_build(state, a):
    tag = ctx = None
    i = 0
    while i < len(a):
        if a[i] in ("-q", "--quiet"):
            i += 1
        elif a[i] in ("-t", "--tag"):
            tag, i = a[i + 1], i + 2
        elif a[i] in ("-f", "--file"):
            i += 2
        elif a[i].startswith("-"):
            die(f"fake docker: unsupported build flag {a[i]}", 127)
        else:
            ctx, i = a[i], i + 1
    if os.environ.get("FAKE_BUILD_FAIL") and tag.startswith(os.environ["FAKE_BUILD_FAIL"]):
        die("ERROR: failed to solve: the build failed")
    image_id = hash_dir(ctx)
    set_tag(state, tag, image_id)
    print(image_id)
    return 0


def h_tag(state, a):
    image_id = resolve(state, a[0])
    if image_id is None:
        die(f"Error response from daemon: No such image: {a[0]}")
    set_tag(state, a[1], image_id)
    return 0


def h_rmi(state, a):
    rc = 0
    for ref in a:
        image_id = resolve(state, ref)
        if image_id is None:
            print(f"Error response from daemon: No such image: {ref}", file=sys.stderr)
            rc = 1
            continue
        image = state["images"][image_id]
        if ref in image["tags"]:
            # Like Docker: the last name of an image that a container uses stays.
            if len(image["tags"]) == 1 and in_use(state, image_id):
                print(
                    f"Error response from daemon: conflict: unable to remove {ref} (must force)",
                    file=sys.stderr,
                )
                rc = 1
                continue
            image["tags"].remove(ref)
        elif in_use(state, image_id):
            print(f"Error: image {ref} is in use by a container", file=sys.stderr)
            rc = 1
            continue
        else:
            image["tags"] = []
        drop_if_dangling(state, image_id)
    return rc


def h_load(state, a):
    fields = dict(line.split("=", 1) for line in sys.stdin.read().splitlines() if "=" in line)
    if os.environ.get("FAKE_LOAD_FAIL"):
        die("Error processing tar file(exit status 1): unexpected EOF")
    set_tag(state, fields["IMAGE"], web_id(fields["CONTENT"]))
    print(f"Loaded image: {fields['IMAGE']}")  # what deploy.sh reads the image's name from
    return 0


# --- networks ---------------------------------------------------------------------------------------------


def h_network(state, a):
    sub, rest = a[0], a[1:]
    if sub == "inspect":
        if rest[0] not in state["networks"]:
            die(f"Error: No such network: {rest[0]}")
        return 0
    if sub == "create":
        state["networks"].append(rest[0])
        return 0
    if sub == "connect":
        net, name = rest
        if name not in state["containers"]:
            die(f"Error response from daemon: No such container: {name}")
        networks = state["containers"][name]["networks"]
        if net not in networks:
            networks.append(net)
        return 0
    die(f"fake docker: unsupported: network {sub}", 127)


# --- containers -------------------------------------------------------------------------------------------


def parse_run(a):
    opts, flags, i = {}, set(), 0
    while i < len(a) and a[i].startswith("-"):
        if a[i] in BOOL_FLAGS:
            flags.add(a[i])
            i += 1
        elif a[i] in VALUE_FLAGS:
            opts.setdefault(a[i], []).append(a[i + 1])
            i += 2
        else:
            die(f"fake docker: unsupported run flag {a[i]}", 127)
    return opts, flags, a[i], a[i + 1 :]


def h_run(state, a):
    opts, flags, ref, cmd = parse_run(a)
    image_id = resolve(state, ref)
    if image_id is None and not ref.startswith(("showbug-", "sha256:")):
        # Like Docker: a registry image (stock Caddy) is pulled by the first run that names it.
        image_id = web_id(f"pulled {ref}")
        set_tag(state, ref, image_id)
    if image_id is None:
        die(f"Unable to find image '{ref}' locally", 125)
    for path in opts.get("--env-file", []):
        if not os.path.exists(path):
            die(f"docker: open {path}: no such file or directory", 125)
    for net in opts.get("--network", []):
        if net not in state["networks"]:
            die(f"docker: Error response from daemon: network {net} not found", 125)
    if "-d" not in flags:  # a helper that runs to completion: the Caddyfile check and the migration
        if cmd[:2] == ["caddy", "validate"]:
            return 1 if os.environ.get("FAKE_CADDY_INVALID") else 0
        if cmd[:2] == ["python", "-c"]:
            if os.environ.get("FAKE_MIGRATE_FAIL"):
                die("migration failed", 1)
            print("migrations applied: []")
        return 0
    name = opts["--name"][0]
    if name in state["containers"]:
        die(
            f'docker: Error response from daemon: Conflict. The container name "/{name}" is already in use',
            125,
        )
    state["seq"] += 1
    state["containers"][name] = {
        "image": image_id,
        "config_image": ref,
        "status": "running",
        "restarts": 0,
        "restart": opts.get("--restart", ["no"])[0],
        "labels": dict(x.split("=", 1) for x in opts.get("--label", [])),
        "log": dict(x.split("=", 1) for x in opts.get("--log-opt", [])),
        "networks": list(opts.get("--network", ["bridge"])),
        "created": state["seq"],
    }
    print(f"{state['seq']:064x}")
    return 0


def h_rm(state, a):
    rc = 0
    for name in [x for x in a if not x.startswith("-")]:
        if name in state["containers"]:
            image_id = state["containers"].pop(name)["image"]
            if image_id in state["images"]:
                drop_if_dangling(state, image_id)
        else:
            print(f"Error response from daemon: No such container: {name}", file=sys.stderr)
            rc = 1
    return rc


def h_stop(state, a):
    names, i, rc = [], 0, 0
    while i < len(a):
        if a[i] in ("-t", "--time"):
            i += 2
        else:
            names.append(a[i])
            i += 1
    # Like docker: the ones that exist stop, and a missing one makes the exit status 1.
    for name in names:
        if name in state["containers"]:
            state["containers"][name]["status"] = "exited"
        else:
            print(f"Error response from daemon: No such container: {name}", file=sys.stderr)
            rc = 1
    return rc


def h_rename(state, a):
    old, new = a
    if old not in state["containers"]:
        die(f"Error response from daemon: No such container: {old}")
    if new in state["containers"]:
        die(f'Error response from daemon: Conflict. The container name "/{new}" is already in use')
    state["containers"][new] = state["containers"].pop(old)
    return 0


def h_update(state, a):
    policy, names, i, rc = None, [], 0, 0
    while i < len(a):
        if a[i] == "--restart":
            policy, i = a[i + 1], i + 2
        else:
            names.append(a[i])
            i += 1
    for name in names:
        if name in state["containers"]:
            state["containers"][name]["restart"] = policy
        else:
            print(f"Error response from daemon: No such container: {name}", file=sys.stderr)
            rc = 1
    return rc


def h_inspect(state, a):
    fmt, names, i = None, [], 0
    while i < len(a):
        if a[i] in ("--format", "-f"):
            fmt, i = a[i + 1], i + 2
        else:
            names.append(a[i])
            i += 1
    name = names[-1]
    c = state["containers"].get(name)
    if c is None:
        die(f"Error: No such container: {name}")
    if fmt is None:
        print(json.dumps(c))
    elif "{{.State.Status}}" in fmt:
        print(
            f"state={c['status']} health=none exit={0 if c['status'] == 'running' else 1} restarts={c['restarts']}"
        )
    elif "Labels" in fmt:
        print(c["labels"].get(re.search(r'"([^"]+)"', fmt).group(1), ""))
    elif "LogConfig" in fmt:
        print(c["log"].get(re.search(r'"([^"]+)"', fmt).group(1), ""))
    elif ".Config.Image" in fmt:
        print(c["config_image"])
    elif ".Image" in fmt:
        print(c["image"])
    else:
        die(f"fake docker: unsupported inspect format {fmt}", 127)
    return 0


def h_logs(state, a):
    name = a[-1]
    if name not in state["containers"]:
        die(f"Error response from daemon: No such container: {name}")
    print(f"LOG-CANARY container {name} wrote this line")
    return 0


def fails(container, name):
    for rule in os.environ.get("FAKE_FAIL", "").split():
        who, _, image_id = rule.partition("@")
        if who == name and (not image_id or container["image"] == image_id):
            return True
    return False


def h_exec(state, a):
    name, cmd = a[0], a[1:]
    c = state["containers"].get(name)
    if c is None:
        die(f"Error response from daemon: No such container: {name}")
    if c["status"] != "running":
        die(f"Error response from daemon: container {name} is not running")
    if name == "caddy":
        return exec_caddy(state, c, cmd)
    if cmd[:2] == ["python", "-c"] and "/readyz" in cmd[2]:
        path = os.path.join(STATE_DIR, "readyz-code.py")
        if not os.path.exists(path):  # the first one: what the gate asks of a new API
            with open(path, "w") as f:
                f.write(cmd[2])
    return 1 if fails(c, name) else 0


def exec_caddy(state, caddy, cmd):
    if cmd[:2] == ["caddy", "reload"]:
        return 0
    if cmd[0] != "wget":
        die(f"fake docker: unsupported exec in caddy: {shlex.join(cmd)}", 127)
    host = re.match(r"http://([^:/]+)", cmd[-1]).group(1)
    if host in ("127.0.0.1", "localhost"):  # Caddy's admin API
        return 0
    # By name, the way Caddy reaches an upstream: a running container with that name, on a network Caddy is on.
    target = state["containers"].get(host)
    if (
        target is None
        or target["status"] != "running"
        or not set(caddy["networks"]) & set(target["networks"])
    ):
        return 1
    if fails(target, host) or f"route:{host}" in os.environ.get("FAKE_FAIL", "").split():
        return 1
    return 0


HANDLERS = {
    "network": h_network, "image": h_image, "build": h_build, "tag": h_tag, "rmi": h_rmi, "load": h_load,
    "run": h_run, "rm": h_rm, "stop": h_stop, "rename": h_rename, "inspect": h_inspect, "logs": h_logs,
    "exec": h_exec, "update": h_update,
}  # fmt: skip


def main():
    argv = sys.argv[1:]
    state = load()
    # Helpers for the test script: not docker calls, so not logged.
    if argv[0] == "_snapshot":
        for name, c in sorted(state["containers"].items()):
            print("container", name, c["image"], c["status"], c.get("restart", "no"))
        for image_id, image in sorted(state["images"].items()):
            print("image", image_id, ",".join(sorted(image["tags"])) or "-")
            for tag in sorted(image["tags"]):
                print("tag", tag, image_id)
        return
    if argv[0] == "_hash":
        print(hash_dir(argv[1]))
        return
    if argv[0] == "_webid":
        print(web_id(argv[1]))
        return
    with open(CALLS, "a") as f:
        f.write("docker " + shlex.join(argv).replace("\n", "\\n") + "\n")
    if argv[0] == "container":  # `docker container inspect` is `docker inspect` for a container
        argv = argv[1:]
    handler = HANDLERS.get(argv[0])
    if handler is None:
        die(f"fake docker: unsupported command: {shlex.join(argv)}", 127)
    rc = handler(state, argv[1:])
    save(state)
    sys.exit(rc)


if __name__ == "__main__":
    main()
