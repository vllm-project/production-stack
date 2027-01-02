/*
Copyright 2027.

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

func TestScaledObjectQueriesAreNamespaceScoped(t *testing.T) {
	scheme := runtime.NewScheme()
	if err := productionstackv1alpha1.AddToScheme(scheme); err != nil {
		t.Fatal(err)
	}

	tests := []struct {
		name      string
		namespace string
	}{
		{name: "busy", namespace: "busy"},
		{name: "idle", namespace: "idle"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			vllmRuntime := &productionstackv1alpha1.VLLMRuntime{
				ObjectMeta: metav1.ObjectMeta{Name: "rt", Namespace: tt.namespace},
				Spec: productionstackv1alpha1.VLLMRuntimeSpec{
					Model: productionstackv1alpha1.ModelSpec{ModelURL: "org/model"},
					AutoscalingConfig: &productionstackv1alpha1.AutoscalingConfig{
						Enabled:         true,
						MinReplicas:     ptr.To(int32(1)),
						MaxReplicas:     4,
						PollingInterval: ptr.To(int32(15)),
						ScaleUpPolicy: productionstackv1alpha1.ScaleUpPolicy{
							StabilizationWindowSeconds: ptr.To(int32(0)),
							PodValue:                   ptr.To(int32(1)),
							PeriodSeconds:              ptr.To(int32(60)),
						},
						ScaleDownPolicy: productionstackv1alpha1.ScaleDownPolicy{
							StabilizationWindowSeconds: ptr.To(int32(300)),
							PodValue:                   ptr.To(int32(1)),
							PeriodSeconds:              ptr.To(int32(60)),
							ScaleToZeroDelaySeconds:    ptr.To(int32(1800)),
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

			wantQueries := map[string]string{
				"vllm_requests_running": `sum(vllm:num_requests_running{namespace="` + tt.namespace + `", job="rt"})`,
				"vllm_generation_tokens_rate": `sum(rate(vllm:generation_tokens_total{namespace="` + tt.namespace +
					`", job="rt"}[1m]))`,
				"vllm_prompt_tokens_rate": `sum(rate(vllm:prompt_tokens_total{namespace="` + tt.namespace +
					`", job="rt"}[1m]))`,
			}

			spec, ok := applied.Object["spec"].(map[string]interface{})
			if !ok {
				t.Fatal("ScaledObject spec has unexpected type")
			}
			triggers, ok := spec["triggers"].([]map[string]interface{})
			if !ok {
				t.Fatal("ScaledObject triggers have unexpected type")
			}
			seen := make(map[string]bool)
			for _, trigger := range triggers {
				metadata, ok := trigger["metadata"].(map[string]string)
				if !ok {
					t.Fatal("trigger metadata has unexpected type")
				}
				metricName := metadata["metricName"]
				wantQuery, found := wantQueries[metricName]
				if !found {
					continue
				}
				if metadata["query"] != wantQuery {
					t.Errorf("%s query = %q, want %q", metricName, metadata["query"], wantQuery)
				}
				seen[metricName] = true
			}
			for metricName := range wantQueries {
				if !seen[metricName] {
					t.Errorf("missing trigger %q", metricName)
				}
			}
		})
	}
}
