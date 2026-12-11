"""`main`'s model-picker provider list for the home in HERMES_HOME (run in `main`'s environment): one JSON
line of `{slug, name, auth, n}` rows, as `model.options` builds them for the TUI."""

import json
import os
import sys

sys.path.insert(0, os.getcwd())


def main() -> None:
    from hermes_cli.env_loader import load_hermes_dotenv

    load_hermes_dotenv(hermes_home=os.environ["HERMES_HOME"])
    from hermes_cli.inventory import build_model_options_payload, load_picker_context

    payload = build_model_options_payload(
        load_picker_context(), explicit_only=False, include_unconfigured=True, refresh=False
    )
    rows = payload.get("providers") or []
    print(
        json.dumps(
            [
                {
                    "slug": r.get("slug"),
                    "name": r.get("name"),
                    "auth": r.get("authenticated", r.get("configured")),
                    "n": len(r.get("models") or []),
                }
                for r in rows
            ]
        )
    )


main()
