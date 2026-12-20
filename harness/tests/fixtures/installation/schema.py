if __name__ == "__main__":
    import contextlib
    import io
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, sys.argv[1])
    from scripts import host_admission_cli as cli
    from tests.fixtures.host_admission import request

    Path("valid-request.json").write_text(json.dumps(request()))
    with contextlib.redirect_stdout(io.StringIO()) as output:
        assert cli.main(["preview", "--request", "valid-request.json"]) == 1
    assert json.loads(output.getvalue())["reason"] == "missing-prerequisite"
