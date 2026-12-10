/*
Copyright 2024.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/

package controller

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	goruntime "runtime"
	"strings"
	"testing"
	"time"

	appsv1 "k8s.io/api/apps/v1"
	corev1 "k8s.io/api/core/v1"
	apiextensionsv1 "k8s.io/apiextensions-apiserver/pkg/apis/apiextensions/v1"
	"k8s.io/apimachinery/pkg/api/equality"
	"k8s.io/apimachinery/pkg/api/meta"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/envtest"
	"sigs.k8s.io/yaml"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

const upgradeTestdata = "testdata/upgrade"

// TestUpgradeFromOperatorWithoutMode upgrades a cluster from the operator
// before lmCacheConfig.mode and CacheServer.spec.mode existed. The API server
// starts with that operator's CRDs and holds custom resources plus the
// Deployments and Services it rendered for them (testdata/upgrade). The CRDs
// are then replaced with this tree's, and this tree's reconcilers run against
// that state.
func TestUpgradeFromOperatorWithoutMode(t *testing.T) {
	s := runtime.NewScheme()
	for _, add := range []func(*runtime.Scheme) error{
		clientgoscheme.AddToScheme, productionstackv1alpha1.AddToScheme, apiextensionsv1.AddToScheme,
	} {
		if err := add(s); err != nil {
			t.Fatal(err)
		}
	}
	env := &envtest.Environment{
		CRDDirectoryPaths:     []string{filepath.Join(upgradeTestdata, "crds")},
		ErrorIfCRDPathMissing: true,
		Scheme:                s,
		BinaryAssetsDirectory: filepath.Join("..", "..", "bin", "k8s",
			fmt.Sprintf("1.29.0-%s-%s", goruntime.GOOS, goruntime.GOARCH)),
	}
	cfg, err := env.Start()
	if err != nil {
		t.Fatalf("start envtest: %v", err)
	}
	defer func() { _ = env.Stop() }()
	c, err := client.New(cfg, client.Options{Scheme: s})
	if err != nil {
		t.Fatal(err)
	}

	ctx := context.Background()
	key := func(n string) client.ObjectKey { return client.ObjectKey{Namespace: "default", Name: n} }
	readYAML := func(file string, obj any) {
		t.Helper()
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if err := yaml.Unmarshal(raw, obj); err != nil {
			t.Fatalf("%s: %v", file, err)
		}
	}
	create := func(obj client.Object) {
		t.Helper()
		obj.SetNamespace("default")
		if err := c.Create(ctx, obj); err != nil {
			t.Fatalf("create %s: %v", obj.GetName(), err)
		}
	}
	getDep := func(n string) *appsv1.Deployment {
		t.Helper()
		dep := &appsv1.Deployment{}
		if err := c.Get(ctx, key(n), dep); err != nil {
			t.Fatalf("get Deployment %s: %v", n, err)
		}
		return dep
	}
	getSvc := func(n string) *corev1.Service {
		t.Helper()
		svc := &corev1.Service{}
		if err := c.Get(ctx, key(n), svc); err != nil {
			t.Fatalf("get Service %s: %v", n, err)
		}
		return svc
	}
	getRT := func(n string) *productionstackv1alpha1.VLLMRuntime {
		t.Helper()
		rt := &productionstackv1alpha1.VLLMRuntime{}
		if err := c.Get(ctx, key(n), rt); err != nil {
			t.Fatalf("get VLLMRuntime %s: %v", n, err)
		}
		return rt
	}
	// The stored lmCacheConfig.mode, read untyped so a pruned field shows as absent.
	readMode := func(n string) (bool, string) {
		t.Helper()
		u := &unstructured.Unstructured{}
		u.SetAPIVersion(productionstackv1alpha1.GroupVersion.String())
		u.SetKind("VLLMRuntime")
		if err := c.Get(ctx, key(n), u); err != nil {
			t.Fatal(err)
		}
		m, found, _ := unstructured.NestedString(u.Object, "spec", "lmCacheConfig", "mode")
		return found, m
	}
	kvConfig := func(dep *appsv1.Deployment) string {
		args := strings.Join(dep.Spec.Template.Spec.Containers[0].Args, " ")
		if i := strings.Index(args, "--kv-transfer-config"); i >= 0 {
			return args[i:]
		}
		return ""
	}
	lmcacheCondition := func(n string) *metav1.Condition {
		return meta.FindStatusCondition(getRT(n).Status.Conditions, productionstackv1alpha1.ConditionLMCacheConfigured)
	}

	// The old operator's state: the custom resources and what it rendered for
	// them, read back so the API server's defaults are in what later reads
	// compare with.
	names := []string{"rt-sample", "rt-sample-inprocess", "rt-on-minimal", "rt-off-absent", "rt-on-v0", "cs-sample", "cs-legacy"}
	oldDep := map[string]*appsv1.Deployment{}
	oldSvc := map[string]*corev1.Service{}
	for _, n := range names {
		u := &unstructured.Unstructured{}
		readYAML(filepath.Join(upgradeTestdata, "objects", n+".yaml"), &u.Object)
		create(u)
		dep := &appsv1.Deployment{}
		readYAML(filepath.Join(upgradeTestdata, "rendered", n+".deployment.yaml"), dep)
		create(dep)
		svc := &corev1.Service{}
		readYAML(filepath.Join(upgradeTestdata, "rendered", n+".service.yaml"), svc)
		create(svc)
		oldDep[n] = getDep(n)
		oldSvc[n] = getSvc(n)
	}

	// The old CRD has no lmCacheConfig.mode, so the API server prunes it: the
	// reason crd.rst installs the new CRDs before mode is set.
	if found, m := readMode("rt-sample-inprocess"); found {
		t.Errorf("rt-sample-inprocess: mode %q kept under the old CRD; want it pruned", m)
	}

	// Replace the CRDs with this tree's.
	for _, f := range []string{"production-stack.vllm.ai_vllmruntimes.yaml", "production-stack.vllm.ai_cacheservers.yaml"} {
		next := &apiextensionsv1.CustomResourceDefinition{}
		readYAML(filepath.Join("..", "..", "config", "crd", "bases", f), next)
		cur := &apiextensionsv1.CustomResourceDefinition{}
		if err := c.Get(ctx, client.ObjectKey{Name: next.Name}, cur); err != nil {
			t.Fatal(err)
		}
		cur.Spec = next.Spec
		if err := c.Update(ctx, cur); err != nil {
			t.Fatalf("update CRD %s: %v", f, err)
		}
	}
	// Wait until the new schema serves: the default mode shows on a stored runtime.
	for i := 0; ; i++ {
		if found, _ := readMode("rt-sample"); found {
			break
		}
		if i == 100 {
			t.Fatal("the new VLLMRuntime CRD did not start serving the mode default")
		}
		time.Sleep(100 * time.Millisecond)
	}

	// Runtimes stored with LMCache on and no mode read back as Multiprocess;
	// a runtime without lmCacheConfig gets no mode.
	for _, n := range []string{"rt-sample", "rt-sample-inprocess", "rt-on-minimal", "rt-on-v0"} {
		if found, m := readMode(n); !found || m != string(productionstackv1alpha1.LMCacheModeMultiprocess) {
			t.Errorf("%s after the CRD upgrade: found=%v mode=%q; want Multiprocess", n, found, m)
		}
	}
	if found, m := readMode("rt-off-absent"); found {
		t.Errorf("rt-off-absent after the CRD upgrade: mode %q; want none", m)
	}

	// The documented migration: new CRDs, then mode: InProcess, then the new
	// operator. The runtime then matches what the old operator rendered.
	vr := &VLLMRuntimeReconciler{Client: c, Scheme: s}
	{
		rt := getRT("rt-on-v0")
		rt.Spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeInProcess
		if err := c.Update(ctx, rt); err != nil {
			t.Fatal(err)
		}
		if vr.deploymentNeedsUpdate(ctx, getDep("rt-on-v0"), getRT("rt-on-v0")) {
			t.Error("rt-on-v0 with mode: InProcess set after the CRD upgrade: needsUpdate=true; want false")
		}
	}
	if vr.deploymentNeedsUpdate(ctx, getDep("rt-off-absent"), getRT("rt-off-absent")) {
		t.Error("rt-off-absent: needsUpdate=true; want false")
	}

	settle := func(n string, rec func() (ctrl.Result, error)) {
		t.Helper()
		for i := 0; i < 8; i++ {
			res, err := rec()
			if err != nil {
				t.Fatalf("reconcile %s round %d: %v", n, i, err)
			}
			if !res.Requeue {
				return
			}
		}
		t.Errorf("reconcile %s: still requeueing after 8 rounds", n)
	}
	reconcileRT := func(n string) {
		t.Helper()
		settle(n, func() (ctrl.Result, error) { return vr.Reconcile(ctx, ctrl.Request{NamespacedName: key(n)}) })
	}
	cr := &CacheServerReconciler{Client: c, Scheme: s}
	reconcileCS := func(n string) {
		t.Helper()
		settle(n, func() (ctrl.Result, error) { return cr.Reconcile(ctx, ctrl.Request{NamespacedName: key(n)}) })
	}
	unchanged := func(n string) {
		t.Helper()
		dep := getDep(n)
		if !equality.Semantic.DeepEqual(dep.Spec.Template, oldDep[n].Spec.Template) {
			t.Errorf("%s: the pod template changed from the old operator's\nold: %s\nnow: %s", n, kvConfig(oldDep[n]), kvConfig(dep))
		}
		if !equality.Semantic.DeepEqual(getSvc(n).Spec.Ports, oldSvc[n].Spec.Ports) {
			t.Errorf("%s: the Service ports changed from the old operator's", n)
		}
	}
	wantCondition := func(n string, status metav1.ConditionStatus, reason string) {
		t.Helper()
		if cond := lmcacheCondition(n); cond == nil || cond.Status != status || cond.Reason != reason {
			t.Errorf("%s: LMCacheConfigured %+v; want %s/%s", n, cond, status, reason)
		}
	}

	// Multiprocess with no cache server address: the engine keeps its pods,
	// still on the in-process connector, and the runtime says why.
	for _, n := range []string{"rt-sample", "rt-sample-inprocess", "rt-on-minimal"} {
		reconcileRT(n)
		unchanged(n)
		if kv := kvConfig(getDep(n)); strings.Contains(kv, "LMCacheMPConnector") || !strings.Contains(kv, `"kv_connector":"LMCacheConnectorV1"`) {
			t.Errorf("%s: %s; want the old LMCacheConnectorV1 config", n, kv)
		}
		wantCondition(n, metav1.ConditionFalse, productionstackv1alpha1.ReasonMultiprocessHostMissing)
	}
	// mode: InProcess set after the CRD upgrade: unchanged, condition True.
	reconcileRT("rt-on-v0")
	unchanged("rt-on-v0")
	wantCondition("rt-on-v0", metav1.ConditionTrue, productionstackv1alpha1.ReasonLMCacheConfigValid)
	// LMCache off: unchanged, no condition.
	reconcileRT("rt-off-absent")
	unchanged("rt-off-absent")
	if cond := lmcacheCondition("rt-off-absent"); cond != nil {
		t.Errorf("rt-off-absent: LMCacheConfigured %+v; want none", cond)
	}

	// Scaling a held runtime still applies, and the pod template stays as it was.
	{
		rt := getRT("rt-sample")
		rt.Spec.DeploymentConfig.Replicas = 3
		if err := c.Update(ctx, rt); err != nil {
			t.Fatal(err)
		}
		reconcileRT("rt-sample")
		if r := getDep("rt-sample").Spec.Replicas; r == nil || *r != 3 {
			t.Errorf("rt-sample while held: replicas %v; want 3", r)
		}
		unchanged("rt-sample")
	}
	// A held runtime that then gets mode: InProcess goes from held to True
	// with no change to its pods.
	{
		rt := getRT("rt-sample-inprocess")
		rt.Spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeInProcess
		if err := c.Update(ctx, rt); err != nil {
			t.Fatal(err)
		}
		reconcileRT("rt-sample-inprocess")
		unchanged("rt-sample-inprocess")
		wantCondition("rt-sample-inprocess", metav1.ConditionTrue, productionstackv1alpha1.ReasonLMCacheConfigValid)
	}
	// A new Multiprocess runtime with an address gets the MP connector with
	// that host and port.
	{
		rt := &productionstackv1alpha1.VLLMRuntime{}
		rt.Name = "rt-host"
		rt.Spec = getRT("rt-on-minimal").Spec
		rt.Spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeMultiprocess
		rt.Spec.LMCacheConfig.Multiprocess.Host = "tcp://cs-sample.default.svc.cluster.local"
		rt.Spec.LMCacheConfig.Multiprocess.Port = 8000
		create(rt)
		reconcileRT("rt-host")
		kv := kvConfig(getDep("rt-host"))
		for _, want := range []string{
			`"kv_connector":"LMCacheMPConnector"`,
			`"lmcache.mp.host":"tcp://cs-sample.default.svc.cluster.local"`,
			`"lmcache.mp.port":8000`,
		} {
			if !strings.Contains(kv, want) {
				t.Errorf("rt-host: %s; want %s", kv, want)
			}
		}
		wantCondition("rt-host", metav1.ConditionTrue, productionstackv1alpha1.ReasonLMCacheConfigValid)
	}

	// A CacheServer stored without mode reads back as Multiprocess and moves
	// to `lmcache server` on its stored port.
	reconcileCS("cs-sample")
	cmd := getDep("cs-sample").Spec.Template.Spec.Containers[0].Command
	if got := strings.Join(cmd, " "); !strings.Contains(got, "lmcache server") || !strings.Contains(got, "--port 8000") {
		t.Errorf("cs-sample: command %q; want lmcache server on the stored port 8000", got)
	}
	// Its Service moves off the old http 80 -> 8000, the port lm:// URLs use,
	// to zmq on the stored port plus the metrics port.
	var ports []string
	for _, p := range getSvc("cs-sample").Spec.Ports {
		ports = append(ports, fmt.Sprintf("%s %d -> %s", p.Name, p.Port, p.TargetPort.String()))
	}
	if got, want := strings.Join(ports, ", "), "zmq 8000 -> 8000, metrics 8080 -> 8080"; got != want {
		t.Errorf("cs-sample: Service ports %q; want %q", got, want)
	}

	// The same CacheServer with mode: Legacy set after the CRD upgrade keeps
	// lmcache_server, its pod template and http 80 -> 8000. The Deployment
	// strategy is not compared: the old operator ignored deploymentStrategy,
	// and this one applies it.
	{
		cs := &productionstackv1alpha1.CacheServer{}
		if err := c.Get(ctx, key("cs-legacy"), cs); err != nil {
			t.Fatal(err)
		}
		cs.Spec.Mode = productionstackv1alpha1.CacheServerModeLegacy
		if err := c.Update(ctx, cs); err != nil {
			t.Fatal(err)
		}
		reconcileCS("cs-legacy")
		if got := strings.Join(getDep("cs-legacy").Spec.Template.Spec.Containers[0].Command, " "); !strings.Contains(got, "lmcache_server") {
			t.Errorf("cs-legacy: command %q; want lmcache_server", got)
		}
		unchanged("cs-legacy")
	}
}
