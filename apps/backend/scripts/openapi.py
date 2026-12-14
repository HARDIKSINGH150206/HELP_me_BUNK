"""`make openapi`: write the API's OpenAPI schema as JSON (P5-06, ARCHITECTURE §12).

The schema is built from the routers alone (`app.main.openapi_schema`), so this
needs no .env, database or Redis. The output is committed next to the generated
frontend types; CI regenerates both and fails if either is stale.
"""

import argparse
import json
from pathlib import Path

from app.main import openapi_schema


def render() -> str:
    return json.dumps(openapi_schema(), indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="where to write the schema")
    args = parser.parse_args()
    args.output.write_text(render(), encoding="utf-8")


if __name__ == "__main__":
    main()
