# Security

## Report a problem

To report a security problem, open the **Security and quality** tab of this
repository on GitHub and choose **Report a vulnerability**. Only the
maintainers can see your report, so please don't describe the problem in a
public issue.

Include the commit from `git rev-parse HEAD`, how you installed CUDA
Explorer, which component was affected and what happened. Describe the
impact and the smallest example you can share safely. Remove credentials,
installation records, private URLs, headers, account data and proprietary
code from reports and screenshots. Fixes go to the latest `main`, so check
that the problem still occurs there.

For build failures, wrong results or other ordinary bugs, see
[the issue tracker](https://github.com/ademeure/cudaexplorer/issues).

## What CUDA Explorer protects

Each installation has one owner, who runs their own code on their own
accounts. A self-hosted studio can also serve people the owner invites.

* **On Modal**, the web and MCP addresses are public, so the tokens are the
  boundary. The owner token controls everything, including the console, the
  settings and GPU spending. The sign-in link that `uv run deploy.py` and
  `uv run deploy.py open` print works once, within ten minutes, and until then
  it signs in whoever opens it, so treat it like the token. A studio agent token reaches the studio's tools
  and GPU work, but not the console. A KernelBox agent token runs GPU jobs
  billed to your account. Browser sessions use `HttpOnly`, `Secure`,
  `SameSite=Strict` cookies, and the console also checks a CSRF token. A
  signed-out session stays signed out after the studio restarts. The studio
  also deploys a second web address, used when the console switches between
  preemptible and non-preemptible containers, and a sign-out at either address
  holds at both within a few seconds. The list of sign-outs is kept in your own
  Modal workspace. While the studio can't read it, or after a week in which
  nobody used the studio, you have to sign in again.
* **On your computer**, `local.py` serves on `127.0.0.1` only. The services
  refuse requests whose `Host` or `Origin` names another site, so a web page
  cannot reach them through your browser. On Linux the studio also refuses
  connections from other user accounts, and the local KernelBox needs its
  token. Anyone who can act as your user account can use them. The ISA
  viewer serves only public reference data.
* **On a self-hosted studio** ([docs/self-hosting.md](self-hosting.md)),
  each person the owner invites registers with a name and a password. In the
  default install each person gets a workspace of their own, served by a
  process with its own file system view, its own cgroup and a Landlock
  sandbox. There, one person must not be able to read or change another
  person's workspace, reach the owner console, or leave their sandbox. The
  owner can see and remove every workspace. An install with
  `--retention shared` gives everyone one workspace and does not separate
  people from each other. With person isolation turned off, each person
  keeps their own workspace and the Landlock sandbox, but not the private
  file system view or the cgroup.
* **Code you submit**, such as CUDA kernels and Python harnesses, runs on
  Modal GPU workers that have no network access. A dedicated Linux GPU
  server isolates the worker with Landlock.

A report is in scope if someone could act in an installation or read its
data without the matching token, if an agent token could reach the console,
if a web page or another local user could use a local service, if one
person on a self-hosted studio could reach another person's workspace or the
owner console, if an API
could read or write files outside the workspace, or if submitted code could
escape its worker. What the owner token itself allows is not a
vulnerability. Report problems in Modal, NVIDIA tools or browsers to their
own projects.

## If a token leaks

Replace it from the installation machine with
`uv run deploy.py --rotate-tokens all`, or name `owner` or `agents` to
replace fewer. Repeat `--env` and `--kernelbox-only` if you installed with
them. A new owner token signs out every browser, and `uv run deploy.py open`
prints a new sign-in link.
[Replace a leaked token](modal.md#replace-a-leaked-token) explains
the options and what to update on other computers.
