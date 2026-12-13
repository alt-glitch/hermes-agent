"""`hermes plugins validate <path>`: everything that can be checked without running the plugin's code.

The manifest parses; its API version is one this Hermes loads; every `module:function` it names points at a
module file inside the plugin; declared files (skills, pages) exist inside it; no symlink leaves it. Running
the code is `doctor`'s job.
"""

from pathlib import Path

from hermes.plugins.installation.previous import diagnose
from hermes.plugins.runtime.host import unbound_backends

Check = tuple[bool, str, str]


def check(path: Path) -> list[Check]:
    from hermes_plugin import API_VERSION, ManifestError, load_manifest

    from hermes.plugins.installation.fetch import FetchError, contained
    from hermes.plugins.runtime.discover import PREVIOUS_MANIFESTS

    if not path.is_dir():
        return [(False, "plugin directory", f"{path} is not a directory")]
    try:
        manifest = load_manifest(path)
    except ManifestError as error:
        if any((path / old).is_file() for old in PREVIOUS_MANIFESTS) and not (path / "plugin.toml").exists():
            return [(False, "manifest", "plugin.yaml is the previous plugin API; port it to plugin.toml"),
                    *((finding.portable, f"{finding.where} {finding.what}", finding.becomes)
                      for finding in diagnose(path))]
        return [(False, "manifest", str(p)) for p in error.problems]
    results: list[Check] = [(True, "manifest", f"{manifest.id} {manifest.version}, plugin API {manifest.api}")]
    results.append((API_VERSION.loads(manifest.api), "plugin API",
                    f"this Hermes offers {API_VERSION}" if API_VERSION.loads(manifest.api)
                    else f"needs {manifest.api}; this Hermes offers {API_VERSION}"))
    for problem in unbound_backends(manifest):
        results.append((False, "backend", problem))
    for where, ref in manifest.refs():
        found = _module_file(path, ref.module)
        results.append((found is not None, f"{where} {ref}", "" if found else f"no module {ref.module} in the plugin"))
    for label, relative in [("skills", manifest.skills), *(("page", p.entry) for p in manifest.pages)]:
        if relative:
            target = (path / relative).resolve()
            inside = target.is_relative_to(path.resolve()) and target.exists()
            results.append((inside, f"{label} {relative}", "" if inside else "missing or outside the plugin"))
    try:
        contained(path)
        results.append((True, "files", "no symlink leaves the plugin"))
    except FetchError as error:
        results.append((False, "files", str(error)))
    return results


def _module_file(root: Path, module: str) -> Path | None:
    base = root.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
            return candidate
    return None
