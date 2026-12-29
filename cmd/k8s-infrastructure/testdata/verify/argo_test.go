package verify

import (
	"bytes"
	"io"
	"maps"
	"os"
	"reflect"
	"testing"

	"gopkg.in/yaml.v3"
)

func TestBaselineArgo(t *testing.T) {
	const digest = "9a87f2b3e14c278f12501eb0ef5c3955b27cf05370ca425381c6a908cf85a5c5"
	const upstream = "https://raw.githubusercontent.com/argoproj/argo-cd/e258ee23c3e52266d407572f4bcdfe7d9ed36cb5/manifests/install.yaml"
	const overlay = root + "clusters/local-kind/kind-baseline/addons/argocd/"
	dir := t.TempDir()
	install := verified(t, os.Getenv("K484_TOOLS")+"/"+digest, digest)
	configuration := verified(t, overlay+"kustomization.yaml", "eac99b5aa70f95b7f3084f8904bfa7c24cf05f2b5f58c16ddc11bfae302f8071")
	for name, data := range map[string][]byte{
		"install.yaml":           install,
		"kustomization.yaml":     bytes.ReplaceAll(configuration, []byte(upstream), []byte("install.yaml")),
		"namespace.yaml":         verified(t, overlay+"namespace.yaml", "352e9147ebad40318894691bf21710af8079e2ab8ddd15cec5d38e81a1a5cc08"),
		"redis-pull-policy.yaml": verified(t, overlay+"redis-pull-policy.yaml", "328f4cb682374301e421cb5f478a5cd820b570333bd05e28c0e013b56ecb25d9"),
	} {
		writeFixture(t, dir+"/"+name, data)
	}
	rendered := kustomize(t, dir)
	compareArgo(t, install, rendered)
	checkRender(t, rendered, "5337d72923674b5fef33fa606df681cd7c3ae72f019a161f408dbac7a27a05d1", "registered-kind-argocd", "foreign")
}

type metadata struct {
	Name, Namespace string
	Labels          map[string]string
}
type resource struct {
	Kind     string
	Metadata metadata
	Spec     struct {
		Selector any
		Template struct {
			Metadata metadata
			Spec     struct {
				Containers []struct {
					Name, Image string
					Policy      string `yaml:"imagePullPolicy"`
				}
			}
		}
	}
}

func inventory(t *testing.T, data []byte) map[string]resource {
	objects := map[string]resource{}
	dec := yaml.NewDecoder(bytes.NewReader(data))
	for {
		var obj resource
		err := dec.Decode(&obj)
		if err == io.EOF {
			return objects
		}
		if err != nil {
			t.Fatal(err)
		}
		key := obj.Kind + "/" + obj.Metadata.Name
		if _, exists := objects[key]; exists || obj.Kind == "" || obj.Metadata.Name == "" {
			t.Fatal("invalid or duplicate object", key)
		}
		objects[key] = obj
	}
}

func compareArgo(t *testing.T, install, rendered []byte) {
	want, got := inventory(t, install), inventory(t, rendered)
	want["Namespace/argocd"] = resource{Metadata: metadata{Labels: map[string]string{
		"app.kubernetes.io/name": "argocd", "app.kubernetes.io/managed-by": "k8s-infrastructure", "app.kubernetes.io/part-of": "kubernetes-substrate",
	}}}
	if len(got) != len(want) {
		t.Fatal("Argo inventory changed")
	}
	controllers := 0
	for key, source := range want {
		obj := got[key]
		labels := map[string]string{}
		maps.Copy(labels, source.Metadata.Labels)
		labels["infra.k8s-infrastructure.io/owner"] = "registered-kind-argocd"
		if !maps.Equal(labels, obj.Metadata.Labels) {
			t.Fatal("ownership changed", key)
		}
		if obj.Kind == "Deployment" || obj.Kind == "StatefulSet" {
			controllers++
			if obj.Metadata.Namespace != "argocd" || !reflect.DeepEqual(source.Spec.Selector, obj.Spec.Selector) || !maps.Equal(source.Spec.Template.Metadata.Labels, obj.Spec.Template.Metadata.Labels) {
				t.Fatal("controller selection changed", key)
			}
		}
	}
	redis := got["Deployment/argocd-redis"].Spec.Template.Spec.Containers
	if controllers != 7 || len(redis) != 1 || redis[0].Name != "redis" || redis[0].Policy != "IfNotPresent" || redis[0].Image != "docker.io/library/redis@sha256:08ad0b1d280850169a790dba1393ff7a90aef951fc19632cf4d3ce4f78e679ba" {
		t.Fatal("controller or Redis policy changed")
	}
	t.Logf("%d owned resources, %d controllers", len(got), controllers)
}
