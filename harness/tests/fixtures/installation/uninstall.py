if __name__ == "__main__":
    from importlib.util import find_spec

    assert find_spec("k8s_infrastructure_provider") is None
    assert find_spec("k8s_infrastructure_qualification") is None
    assert find_spec("yaml") is not None
