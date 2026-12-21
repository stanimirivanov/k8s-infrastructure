"""Simulate kubectl create, dry-run, drain and identity-guarded scale."""

import json
from copy import deepcopy

from tests.fixtures.minimal_network import ready


class DatabaseCluster:
    def __init__(self):
        self.objects = {}
        self.pods = {}
        self.patches = []
        self.fail_resume = False
        self.change_uid = False
        self.keep_pod_uid = False

    def inventory(self, target, documents):
        return {
            key: self.objects[key] for item in documents if (key := reference(item)) in self.objects
        }

    def start(self, target, item, generation):
        name = item["metadata"]["name"]
        pod = ready(
            {"metadata": {"name": name}, "spec": item["spec"]["template"]["spec"]},
            target.name + "-worker",
            name + "-rs",
        )
        pod["metadata"]["uid"] = name + str(1 if self.keep_pod_uid else generation)
        self.pods[name] = pod

    def list_resources(self, target, kind):
        if kind == "pods":
            return list(self.pods.values())
        return [
            {
                "metadata": {
                    "uid": name + "-rs",
                    "ownerReferences": [{"controller": True, "uid": name}],
                }
            }
            for name in self.pods
        ]

    def kube(self, target, args, documents=None, **kwargs):
        if args[0] == "create":
            assert documents is not None
            item = deepcopy(documents[0])
            if "--dry-run=server" in args:
                return json.dumps(item)
            name = item["metadata"]["name"]
            item["metadata"].update(uid=name, resourceVersion="1")
            self.objects[reference(item)] = item
            if item["kind"] == "Deployment":
                self.start(target, item, 1)
        elif args[0] == "-n" and args[2:4] == ["get", "deployment"]:
            item = deepcopy(self.objects["Deployment", args[4], args[1]])
            if self.change_uid and args[4] not in self.pods:
                item["metadata"]["uid"] = "changed"
            return json.dumps(item)
        elif args[0] == "-n" and args[2] == "patch":
            self.scale(target, args)
        elif args[0] == "-n" and args[2] == "get":
            return json.dumps({"items": []})
        return ""

    def scale(self, target, args):
        changes = json.loads(args[-1])
        name = args[4]
        self.patches.append((name, changes[-1]["value"]))
        if changes[-1]["value"] == 0:
            del self.pods[name]
        elif self.fail_resume:
            raise ValueError("private diagnostic")
        else:
            self.start(target, self.objects["Deployment", name, args[1]], 2)


def reference(item):
    return item["kind"], item["metadata"]["name"], item["metadata"].get("namespace")
