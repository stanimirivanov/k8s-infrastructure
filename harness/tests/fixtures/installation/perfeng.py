if __name__ == "__main__":
    import sys
    from pathlib import Path

    from k8s_infrastructure_provider.perfeng import Lifecycle
    from k8s_infrastructure_provider.runtime import CommandRunner

    provider = sys.argv.pop(1)
    sys.path.insert(0, provider)
    from scripts.local_kind import ACTIONS, COMMAND_TIMEOUT, NAME, NODE_IMAGE

    target = Lifecycle(Path(provider), NAME, NODE_IMAGE, CommandRunner(COMMAND_TIMEOUT))
    raise SystemExit(target.main(actions=ACTIONS))
