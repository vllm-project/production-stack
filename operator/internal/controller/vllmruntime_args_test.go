/*
Copyright 2025.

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
	"slices"
	"testing"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/client-go/kubernetes/scheme"
	"k8s.io/utils/ptr"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

// An option that the user did not set must not reach vLLM, so that the default of vLLM applies.
func TestVLLMDefaultsApplyWhenOptionsAreNotSet(t *testing.T) {
	s := runtime.NewScheme()
	if err := scheme.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	if err := productionstackv1alpha1.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	r := &VLLMRuntimeReconciler{Scheme: s}
	set := map[string]func(*productionstackv1alpha1.VLLMConfig, *bool){
		"prefix-caching":  func(c *productionstackv1alpha1.VLLMConfig, v *bool) { c.EnablePrefixCaching = v },
		"chunked-prefill": func(c *productionstackv1alpha1.VLLMConfig, v *bool) { c.EnableChunkedPrefill = v },
	}
	for option, apply := range set {
		for name, tc := range map[string]struct {
			value   *bool
			on, off bool
		}{
			"not set": {nil, false, false},
			"true":    {ptr.To(true), true, false},
			"false":   {ptr.To(false), false, true},
		} {
			t.Run(option+"/"+name, func(t *testing.T) {
				runtime := &productionstackv1alpha1.VLLMRuntime{ObjectMeta: metav1.ObjectMeta{Name: "a", Namespace: "b"}}
				runtime.Spec.Model.ModelURL = "facebook/opt-125m"
				apply(&runtime.Spec.VLLMConfig, tc.value)
				args := r.deploymentForVLLMRuntime(runtime).Spec.Template.Spec.Containers[0].Args
				if got := slices.Contains(args, "--enable-"+option); got != tc.on {
					t.Errorf("--enable-%s in args = %v, want %v: %v", option, got, tc.on, args)
				}
				if got := slices.Contains(args, "--no-enable-"+option); got != tc.off {
					t.Errorf("--no-enable-%s in args = %v, want %v: %v", option, got, tc.off, args)
				}
			})
		}
	}
}
