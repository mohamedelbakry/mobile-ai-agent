# Isolating the shell tool

The shell tool runs commands the model writes. Today those commands run as the
agent's own user on the host, so a command can read the agent process's
environment through `/proc/<pid>/environ` and reach every secret the host gives
the app. Scrubbing the child environment and refusing paths in `guard()` does
not change that: a planted script walks around both.

Two ways out, in order of preference.

## 1. A host that allows process namespaces

`app/workspace.py` asks the host once, with `unshare -p -f --mount-proc sh -c true`,
and when that works every command runs inside its own process namespace. The
agent's `/proc` entry is then not in the shell's view.

Measured on Render's free instance: `unshare` fails with "Operation not
permitted", `hidepid` is 0, the app runs as uid 1000, and a script planted
through `write_file` + `sh` read the app's environment from
`/proc/<pid>/environ`. So on Render this path is inert: the code is here, the
host cannot use it, and the startup posture line says so.

Measured on an InstaBox sandbox (4 vCPU / 8 GiB): `unshare` is blocked the same
way, but passwordless sudo and a working Docker daemon are available, which is
what section 2 uses.

## 2. A container runner

Run the app as a user that is **not** in the docker group, and give it exactly
one way to reach Docker: a root-owned wrapper that runs one fixed command.

    # /usr/local/bin/sanad-shell  (root:root, 0755, not writable by the app user)
    #!/bin/sh
    [ $# -eq 1 ] || { echo "usage: sanad-shell '<command>'" >&2; exit 2; }
    exec /usr/bin/docker run --rm --network none \
        -v /srv/sanad/work:/work -w /work alpine:3 sh -lc "$1"

    # /etc/sudoers.d/sanad-shell  (root:root, 0440)
    sanad ALL=(root) NOPASSWD: /usr/local/bin/sanad-shell

Nothing in the wrapper takes Docker flags from the caller, so no flag can be
injected: sudo matches the wrapper path, and the command string reaches
`sh -lc` as a single argument inside the container. The workspace is the only
mount, so the host filesystem and the host `/proc` are not in the container's
view. Give the container network access only when the shell tool needs it.

### The bypass test, run on an InstaBox sandbox

Stand-in app process running as `sanad` with `MODEL_API_KEY=SECRET-abc-123`
in its environment, then a planted script run through the wrapper:

| check | result |
| --- | --- |
| host, as the app's own user: `grep MODEL_API_KEY /proc/<pid>/environ` | found (this is the thing being fixed) |
| inside the container: pids visible | 4 |
| inside the container: `/proc/<app pid>/environ` | no such file |
| inside the container: `grep MODEL_API_KEY /proc/1/environ` | 0 matches |
| inside the container: `/` | container root only, no host paths |
| `sanad` calling `docker ps` directly | permission denied on the socket |
| `sanad` asking sudo for another docker command | not permitted |
| `sanad` running the wrapper | works |

## What to do when a host arrives

1. `unshare` works there: nothing to do, the existing check picks it up.
2. It only has Docker: set up section 2, then run the bypass test above and
   keep the table in this file.
3. It has neither: the shell tool cannot be made safe there, and Gmail must
   stay disconnected.
