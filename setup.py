"""Discover the installable packages and map the shared archive implementation."""

from setuptools import find_packages, setup

provider = "k8s_infrastructure_provider"
qualification = "k8s_infrastructure_qualification"
objects = f"{provider}._objects"

# Keep legacy callers on the source already bound into their reviewed archives.
setup(
    packages=[
        *find_packages(
            where="src", include=[provider, f"{provider}.*", qualification, f"{qualification}.*"]
        ),
        objects,
    ],
    package_dir={"": "src", objects: "scripts/kube/_object_helpers"},
)
