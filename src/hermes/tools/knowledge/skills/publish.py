"""`hermes skills publish --to github`: offer a local skill to a skills repository as a pull request, the way
`main` does: fork the repository, branch `add-skill-<name>` from the fork's default branch, upload each file
under `skills/<name>/`, and open the pull request against the original. GitHub's REST API, with the token from
`GITHUB_TOKEN` (or `GH_TOKEN`). ClawHub takes submissions on its website only.
"""

import base64
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.tools.net import DIRECT, Endpoints, Http, Response

API = "https://api.github.com/repos"
CLAWHUB_SUBMIT = "https://clawhub.ai/submit"


def token(environ: Mapping[str, str]) -> str:
    return next((environ[n].strip() for n in ("GITHUB_TOKEN", "GH_TOKEN") if environ.get(n, "").strip()), "")


def github(skill: Path, name: str, repo: str, auth: str, http: Http,
           endpoints: Endpoints = DIRECT) -> tuple[bool, str]:
    """(published, what to tell the person): the pull request's URL, or the step that failed. As in `main`, only
    the fork, the base branch and the pull request are checked; a branch that exists already or an upload GitHub
    answers with an error does not stop the run (the pull request says whether it worked)."""
    headers = {"Authorization": f"token {auth}", "Accept": "application/vnd.github+json"}

    def call(method: str, route: str, body: Any = None) -> Response:
        return http.request(method, endpoints.url(f"{API}/{route}"), headers=headers, json_body=body, timeout=30,
                            raise_for_status=False)

    try:
        forked = call("POST", f"{repo}/forks")
    except OSError as error:
        return False, f"Network error forking repo: {error}"
    if forked.status == 403:
        return False, "GitHub token lacks permission to fork repos"
    if forked.status not in (200, 202):
        return False, f"Failed to fork {repo}: {forked.status}"
    fork = forked.json()["full_name"]
    try:
        default = call("GET", repo).json().get("default_branch") or "main"
    except (OSError, ValueError, AttributeError):
        default = "main"
    try:
        base = call("GET", f"{fork}/git/refs/heads/{default}").json()["object"]["sha"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return False, f"Failed to get base branch: {error}"
    branch = f"add-skill-{name}"
    try:
        call("POST", f"{fork}/git/refs", {"ref": f"refs/heads/{branch}", "sha": base})
    except OSError as error:
        return False, f"Failed to create branch: {error}"
    for file in sorted(p for p in skill.rglob("*") if p.is_file()):
        relative = file.relative_to(skill).as_posix()
        try:
            call("PUT", f"{fork}/contents/skills/{name}/{relative}",
                 {"message": f"Add {name} skill: {relative}", "content": base64.b64encode(file.read_bytes()).decode(),
                  "branch": branch})
        except OSError as error:
            return False, f"Failed to upload {relative}: {error}"
    try:
        pull = call("POST", f"{repo}/pulls", {
            "title": f"Add skill: {name}",
            "body": f"Submitting the `{name}` skill via Hermes Skills Hub.\n\n"
                    "This skill was scanned by the Hermes Skills Guard before submission.",
            "head": f"{fork.split('/')[0]}:{branch}", "base": default})
    except OSError as error:
        return False, f"Network error creating PR: {error}"
    if pull.status == 201:
        return True, f"PR created: {pull.json().get('html_url', '')}"
    return False, f"Failed to create PR: {pull.status} {pull.text()[:200]}"
