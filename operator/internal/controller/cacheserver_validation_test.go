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

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/util/intstr"
	"sigs.k8s.io/controller-runtime/pkg/client"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

// The schema for spec.multiprocess.l1SizeGb and evictionPolicy, checked
// against the API server: l1SizeGb takes a whole number or a decimal string,
// as the server parses --l1-size-gb as a float.
var _ = Describe("CacheServer multiprocess validation", func() {
	ctx := context.Background()

	create := func(i int, l1 any, policy string) error {
		u := &unstructured.Unstructured{}
		readSample(sampleCacheServerFile, u)
		u.SetName(fmt.Sprintf("cs-validation-%d", i))
		Expect(unstructured.SetNestedField(u.Object, l1, "spec", "multiprocess", "l1SizeGb")).To(Succeed())
		Expect(unstructured.SetNestedField(u.Object, policy, "spec", "multiprocess", "evictionPolicy")).To(Succeed())
		err := k8sClient.Create(ctx, u)
		if err == nil {
			DeferCleanup(func() { _ = k8sClient.Delete(ctx, u) })
		}
		return err
	}

	It("accepts whole and fractional sizes and ARC", func() {
		for i, tc := range []struct {
			l1   any
			want intstr.IntOrString
		}{
			{int64(20), intstr.FromInt32(20)},
			{"7.5", intstr.FromString("7.5")},
			{"0.5", intstr.FromString("0.5")},
			{"16", intstr.FromString("16")},
		} {
			Expect(create(i, tc.l1, "ARC")).To(Succeed(), "l1SizeGb %v", tc.l1)
			got := &productionstackv1alpha1.CacheServer{}
			Expect(k8sClient.Get(ctx, client.ObjectKey{Namespace: "default", Name: fmt.Sprintf("cs-validation-%d", i)}, got)).To(Succeed())
			Expect(got.Spec.Multiprocess.L1SizeGB).To(Equal(&tc.want))
			Expect(got.Spec.Multiprocess.EvictionPolicy).To(Equal("ARC"))
		}
	})

	It("rejects sizes that are not positive numbers and unknown policies", func() {
		for i, l1 := range []any{int64(0), int64(-1), "0", "0.0", "7.5GB", "7.", ".5", "abc", 7.5} {
			Expect(create(100+i, l1, "LRU")).NotTo(Succeed(), "l1SizeGb %v", l1)
		}
		Expect(create(200, int64(10), "FIFO")).NotTo(Succeed(), "evictionPolicy FIFO")
	})
})
