if __name__ == "__main__":
    import sys
    import unittest

    from k8s_infrastructure_provider import declarations

    # Load the installed validator before exposing the competing checkout.
    assert callable(declarations.validate_declaration)
    sys.path.append(sys.argv.pop(1))
    unittest.main(module=None)
