"""Collect required GitHub checks for the published revision. Only the final store write can accept it."""

import json
import re
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from urllib.parse import quote

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home, ProfileId, ProfileState
from hermes.core.ids import task_id
from hermes.core.json import JsonArray, JsonObject, JsonValue, parse_json
from hermes.core.profiles.ownership import marker
from hermes.core.units import epoch_seconds
from hermes.kanban.launch import _HOST
from hermes.kanban.tasks import _PR
from hermes.store.kanban import Task, TaskStatus
from hermes.store.kanban_writes import BoardWriter, KanbanRefused

_LOGIN = {"GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR"}
_PROXY = {
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
}
_RECOVERY = "Fix required failures or wait for pending checks, then retry completion. Use kanban_block for human input."


class _Denied(Exception):
    pass


def _environment(home: Home, env: Mapping[str, str], assignee: str | None) -> dict[str, str]:
    """Do not inherit a different profile's gh login or pass model and adapter tokens to gh."""
    profile = ProfileId.parse(assignee) if assignee else home.profile
    if home.store.state(profile) is not ProfileState.LIVE:
        raise _Denied("the assigned profile is unavailable")
    target = home.store.home(profile)
    if marker(home) or marker(target):
        raise _Denied("the assigned profile runs elsewhere")
    allowed = _HOST | _PROXY
    same = profile == home.profile
    if same:
        allowed |= _LOGIN
    secrets = set() if same else set(ConfigStore(home.path).env().raw)
    child = {k: v for k, v in env.items() if k in allowed and k not in secrets}
    local = ConfigStore(target.path).env().resolve(child)
    for key in _LOGIN | _PROXY:
        if key in local:
            child[key] = local[key]
    if not same and not child.get("GH_CONFIG_DIR"):
        child["GH_CONFIG_DIR"] = str(target.path / "gh")
    child["GH_PROMPT_DISABLED"] = "1"
    return child


@dataclass(frozen=True)
class _Github:
    env: Mapping[str, str]
    target: Home

    def read(self, endpoint: str, *, query: str | None = None, pages: bool = False) -> JsonValue:
        if marker(self.target):
            raise _Denied("the assigned profile runs elsewhere")
        command = ["gh", "api", endpoint, "--hostname", "github.com"]
        if query:
            command += ["-f", "query=" + query]
        if pages:
            command += ["--paginate", "--slurp"]
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=self.env,
        )
        if result.returncode:
            if result.returncode == 4 or re.search(r"HTTP 40[134]\b", result.stderr):
                raise _Denied("the assigned profile cannot read this repository")
            raise ValueError("gh API request failed")
        value = parse_json(result.stdout)
        if isinstance(value, dict) and value.get("errors"):
            raise ValueError("incomplete GitHub response")
        return value


def _object(value: JsonValue) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError("expected an object in GitHub evidence")
    return value


def _array(value: JsonValue) -> JsonArray:
    if not isinstance(value, list):
        raise ValueError("expected an array in GitHub evidence")
    return value


def _text(value: JsonValue) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("expected text in GitHub evidence")
    return value


def _id(value: JsonValue) -> int:
    if type(value) is not int:
        raise ValueError("expected an integer id in GitHub evidence")
    return value


def _required(item: JsonObject, app: JsonValue) -> tuple[str, int | None]:
    return _text(item["context"]), _id(app) if app is not None else None


def _classify(run: JsonObject, sha: str) -> str:
    if run.get("head_sha", run.get("sha")) != sha:
        return "stale"
    if "conclusion" in run and run.get("status") != "completed":
        return "pending"
    value = run.get("conclusion", run.get("state"))
    return value if isinstance(value, str) and value in ("success", "failure", "pending") else "infra"


def _evaluate(api: _Github, repo: str, number: str, receipt: dict[str, object]) -> None:
    owner, name = repo.split("/")
    if owner in (".", "..") or name in (".", ".."):
        raise ValueError("invalid repository")
    query = (
        f"{{ repository(owner:{json.dumps(owner)}, name:{json.dumps(name)}) {{ "
        f"pullRequest(number:{number}) {{ headRefOid baseRefName state "
        "baseRef { branchProtectionRule { requiredStatusChecks { context app { databaseId } } } } } } }"
    )
    result = _object(api.read("graphql", query=query))
    repository = _object(result["data"])["repository"]
    if repository is None:
        raise _Denied("repository inaccessible")
    pr = _object(_object(repository)["pullRequest"])
    sha, branch = _text(pr["headRefOid"]), _text(pr["baseRefName"])
    receipt["head_sha"] = sha
    if not re.fullmatch("[a-f0-9]{40}", sha) or pr["state"] not in ("OPEN", "MERGED"):
        raise ValueError("PR closed or head missing")
    protection = _object(_object(pr.get("baseRef") or {}).get("branchProtectionRule") or {})
    required = set()
    for raw in _array(protection.get("requiredStatusChecks", [])):
        item = _object(raw)
        required.add(_required(item, _object(item.get("app") or {}).get("databaseId")))
    rules = api.read(f"repos/{repo}/rules/branches/{quote(branch, safe='')}?per_page=100", pages=True)
    for page in _array(rules):
        for raw in _array(page):
            rule = _object(raw)
            if rule["type"] == "required_status_checks":
                for check in _array(_object(rule["parameters"])["required_status_checks"]):
                    item = _object(check)
                    required.add(_required(item, item.get("integration_id")))
    receipt["required"] = [{"context": context, "app_id": app} for context, app in sorted(required, key=str)]
    if not required:
        receipt["detail"] = "This repository declares no required checks."
        return
    commit = f"repos/{repo}/commits/{sha}"
    pages = _array(api.read(f"{commit}/check-runs?per_page=100&filter=latest", pages=True))
    runs = [_object(item) for page in pages for item in _array(_object(page)["check_runs"])]
    if len({_id(item["id"]) for item in runs}) != _id(_object(pages[0])["total_count"]):
        raise ValueError("incomplete check-run pages")
    statuses: list[JsonObject] = [
        {**_object(item), "sha": sha} for page in _array(api.read(f"{commit}/statuses?per_page=100", pages=True))
        for item in _array(page)
    ]
    checks: list[dict[str, object]] = []
    receipt["checks"] = checks
    for context, app in sorted(required, key=str):
        pinned = app not in (None, -1)
        selected = [
            item
            for item in runs
            if item["name"] == context and (not pinned or _object(item.get("app") or {}).get("id") == app)
        ]
        latest = max(
            (item for item in statuses if item["context"] == context), key=lambda item: _id(item["id"]), default=None
        )
        if latest and not pinned:
            selected.append(latest)
        if not selected:
            if latest and pinned:
                checks.append(
                    dict(
                        name=context,
                        id=latest["id"],
                        url=latest.get("target_url"),
                        head_sha=sha,
                        classification="unverifiable_app",
                        conclusion=latest["state"],
                        required_app_id=app,
                    )
                )
            else:
                checks.append(dict(name=context, head_sha=sha, classification="missing"))
        for item in selected:
            checks.append(
                dict(
                    name=context,
                    id=item["id"],
                    url=item.get("html_url") or item.get("target_url"),
                    head_sha=item.get("head_sha", item.get("sha")),
                    classification=_classify(item, sha),
                    conclusion=item.get("conclusion", item.get("state")),
                )
            )
    final = _object(api.read(f"repos/{repo}/pulls/{number}"))
    if (
        _object(final["head"])["sha"] != sha
        or _object(final["base"])["ref"] != branch
        or (final["state"] == "closed" and not final.get("merged"))
    ):
        receipt.update(classification="stale", detail="PR head or base changed during verification.")
        return
    outcome = next((item["classification"] for item in checks if item["classification"] != "success"), "success")
    receipt.update(ok=outcome == "success", classification=outcome)


def prepare(
    writer: BoardWriter, task: Task, metadata: Mapping[str, object] | None, home: Home, env: Mapping[str, str]
) -> BoardWriter:
    """Bind one URL once, then collect evidence outside SQLite under the selected profile's identity."""
    contract = task.completion_contract
    if not contract or contract == "local-only":
        return writer
    if task.status not in (TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.BLOCKED, TaskStatus.REVIEW):
        raise KanbanRefused(f"cannot complete {task.id}: {task.status}")
    supplied = (metadata or {}).get("published_pr")
    url = supplied if isinstance(supplied, str) else None
    match = _PR.fullmatch(url or "")
    if match and contract == match[1]:
        contract = match[0]
        BoardWriter(writer.db, expected=task, holder=writer.holder).publish(
            task_id(task.id), contract, epoch_seconds(time.time())
        )
        task = replace(task, completion_contract=contract)
    bound = _PR.fullmatch(contract)
    receipt: dict[str, object] = dict(
        ok=False,
        classification="missing",
        head_sha=None,
        pr_url=bound[0] if bound else None,
        checks=[],
        recovery=_RECOVERY,
    )
    if not bound or (supplied is not None and supplied != contract):
        receipt["detail"] = "Supply metadata.published_pr matching the persisted completion contract."
    else:
        try:
            target = home.store.home(ProfileId.parse(task.assignee)) if task.assignee else home
            api = _Github(_environment(home, env, task.assignee), target)
            _evaluate(api, bound[1], bound[2], receipt)
        except (_Denied, Unreadable) as error:
            receipt.update(
                classification="auth", detail=str(error) if isinstance(error, _Denied) else "profile unreadable"
            )
        except OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError, AttributeError:
            receipt.update(classification="infra", detail="GitHub evidence unavailable or incomplete.")
    return BoardWriter(writer.db, expected=task, holder=writer.holder, receipt=receipt)
