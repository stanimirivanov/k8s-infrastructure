"""Model the API objects observed during a minimal-demo Cilium rollout."""

import json
from copy import deepcopy

ROLE = "k8s-infrastructure.io/role"
STAMP = "2026-01-02T03:04:05Z"
CONFIG = "sha256:" + "b" * 64


def status(container, initial):
    state = (
        {"terminated": dict(startedAt=STAMP, finishedAt=STAMP, exitCode=0)}
        if initial
        else {"running": dict(startedAt=STAMP)}
    )
    return dict(name=container["name"], ready=True, restartCount=0, imageID=CONFIG, state=state)


def ready(item, node, owner=None):
    pod = deepcopy(item)
    spec, meta = pod["spec"], pod["metadata"]
    spec["nodeName"] = node
    meta["uid"] = meta["name"] + "-" + node
    if owner:
        meta["ownerReferences"] = [dict(controller=True, uid=owner)]
    pod["status"] = dict(
        phase="Running",
        conditions=[dict(type="Ready", status="True")],
        containerStatuses=[status(c, False) for c in spec["containers"]],
        initContainerStatuses=[status(c, True) for c in spec.get("initContainers", [])],
    )
    return pod


def foundation(target, base):
    controllers = []
    pods = []
    for name, budget in base.CONTROL_PLANE.items():
        node = target.name + "-control-plane"
        meta = dict(
            name=name + "-" + node,
            namespace="kube-system",
            uid=name,
            annotations={"kubernetes.io/config.mirror": "true"},
        )
        spec = dict(nodeName=node, containers=[dict(name=name, resources=base.resources(budget))])
        pods.append(dict(kind="Pod", metadata=meta, spec=spec))
    for name, ns, count, budget in [
        ("coredns", "kube-system", 2, base.COREDNS),
        ("local-path-provisioner", "local-path-storage", 1, base.PROVISIONER),
    ]:
        controllers.append(
            dict(
                kind="Deployment",
                metadata=dict(namespace=ns, name=name, uid=name),
                spec=dict(replicas=count),
            )
        )
        for index in range(count):
            meta = dict(name=f"{name}-{index}", namespace=ns)
            spec = dict(
                nodeSelector={ROLE: "worker"},
                containers=[dict(name=name, resources=base.resources(budget))],
            )
            pods.append(
                ready(
                    dict(kind="Pod", metadata=meta, spec=spec),
                    target.name + "-worker",
                    name + "-rs",
                )
            )
    return controllers, pods


def inspect_image(target, args):
    image = args[-1]
    repo, digest = image.split("@")
    return json.dumps(
        dict(status=dict(id=CONFIG, repoDigests=[repo.rsplit(":", 1)[0] + "@" + digest]))
    )


class Cluster:
    """Track only objects applied to the selected offline target."""

    def __init__(self, target, base):
        self.target = target
        self.controllers, self.pods = foundation(target, base)
        self.events = []
        self.changes = []
        self.volumes = []

    def kube(self, target, args):
        assert target == self.target
        if args[0] == "-n":
            return ""
        replicas = [
            dict(
                metadata=dict(
                    uid=d["metadata"]["uid"] + "-rs",
                    ownerReferences=[dict(controller=True, uid=d["metadata"]["uid"])],
                )
            )
            for d in self.controllers
            if d["kind"] == "Deployment"
        ]
        return json.dumps(
            dict(
                items={
                    "persistentvolumeclaims,persistentvolumes": self.volumes,
                    "deployments,daemonsets,statefulsets,jobs,cronjobs,replicationcontrollers": self.controllers,
                    "replicasets": replicas,
                    "pods": self.pods,
                    "events": self.events,
                }[args[1]]
            )
        )

    def inventory(self, target, documents):
        return {
            (d["kind"], d["metadata"]["name"], "kube-system"): d
            for d in self.controllers
            if d["metadata"]["name"] in {i["metadata"]["name"] for i in documents}
        }

    def apply(self, target, documents):
        for item in deepcopy(documents):
            name = item["metadata"]["name"]
            self.changes.append((item["kind"], name))
            if item["kind"] not in {"Deployment", "DaemonSet"}:
                continue
            item["metadata"].update(uid=name, namespace="kube-system")
            self.controllers.append(item)
            owner = name + "-rs" if item["kind"] == "Deployment" else name
            roles = ["worker"] if name == "cilium-operator" else ["control-plane", "worker"]
            for role in roles:
                pod = dict(
                    kind="Pod",
                    metadata=dict(name=name + "-" + role, namespace="kube-system"),
                    spec=item["spec"]["template"]["spec"],
                )
                self.pods.append(ready(pod, target.name + "-" + role, owner))

    def create(self, target, *, documents):
        for item in documents:
            if item["kind"] == "Pod":
                role = item["spec"]["nodeSelector"][ROLE]
                self.pods.append(ready(item, target.name + "-" + role))
