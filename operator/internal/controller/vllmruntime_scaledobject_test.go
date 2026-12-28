/*
Copyright 2026.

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
	"strings"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/utils/ptr"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"
	"sigs.k8s.io/controller-runtime/pkg/client/interceptor"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

// The keepalive trigger must ask for one replica in total. Anything that makes it follow the
// current replica count or the number of router pods stops the scale-down.
func TestKeepaliveTriggerAsksForOneReplica(t *testing.T) {
	scheme := runtime.NewScheme()
	if err := productionstackv1alpha1.AddToScheme(scheme); err != nil {
		t.Fatal(err)
	}
	vllmRuntime := &productionstackv1alpha1.VLLMRuntime{
		ObjectMeta: metav1.ObjectMeta{Name: "m", Namespace: "default"},
		Spec: productionstackv1alpha1.VLLMRuntimeSpec{
			Model: productionstackv1alpha1.ModelSpec{ModelURL: "org/model"},
			AutoscalingConfig: &productionstackv1alpha1.AutoscalingConfig{
				Enabled:         true,
				MinReplicas:     ptr.To(int32(1)),
				MaxReplicas:     4,
				PollingInterval: ptr.To(int32(15)),
				ScaleUpPolicy: productionstackv1alpha1.ScaleUpPolicy{
					StabilizationWindowSeconds: ptr.To(int32(0)), PodValue: ptr.To(int32(1)), PeriodSeconds: ptr.To(int32(60)),
				},
				ScaleDownPolicy: productionstackv1alpha1.ScaleDownPolicy{
					StabilizationWindowSeconds: ptr.To(int32(300)), PodValue: ptr.To(int32(1)), PeriodSeconds: ptr.To(int32(60)),
					ScaleToZeroDelaySeconds: ptr.To(int32(1800)),
				},
				Triggers: productionstackv1alpha1.TriggerConfig{
					PrometheusAddress:         "http://prometheus:9090",
					RequestsRunningThreshold:  ptr.To(int32(5)),
					GenerationTokensThreshold: ptr.To(int32(100)),
					PromptTokensThreshold:     ptr.To(int32(100)),
				},
			},
		},
	}
	var applied *unstructured.Unstructured
	c := fake.NewClientBuilder().WithScheme(scheme).WithInterceptorFuncs(interceptor.Funcs{
		Patch: func(_ context.Context, _ client.WithWatch, obj client.Object, _ client.Patch, _ ...client.PatchOption) error {
			applied = obj.(*unstructured.Unstructured)
			return nil
		},
	}).Build()
	r := &VLLMRuntimeReconciler{Client: c, Scheme: scheme}
	if err := r.reconcileScaledObject(context.Background(), vllmRuntime); err != nil {
		t.Fatal(err)
	}
	if applied == nil {
		t.Fatal("ScaledObject was not applied")
	}

	triggers := applied.Object["spec"].(map[string]interface{})["triggers"].([]map[string]interface{})
	found := false
	for _, trigger := range triggers {
		metadata := trigger["metadata"].(map[string]string)
		if metadata["metricName"] != "vllm_incoming_keepalive" {
			continue
		}
		found = true
		if metricType, set := trigger["metricType"]; set && metricType != "AverageValue" {
			t.Errorf("metricType %v makes the HPA keep the current replica count", metricType)
		}
		if !strings.HasPrefix(metadata["query"], "max(") {
			t.Errorf("query %q counts router pods", metadata["query"])
		}
		if metadata["threshold"] != "1" {
			t.Errorf("threshold = %s, want 1", metadata["threshold"])
		}
	}
	if !found {
		t.Fatal("no keepalive trigger")
	}
}
