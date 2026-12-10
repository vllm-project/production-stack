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

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
	appsv1 "k8s.io/api/apps/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/meta"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/reconcile"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

// These specs cover a runtime in Multiprocess mode that names no cache server,
// which is how runtimes from before lmCacheConfig.mode existed read back.
var _ = Describe("VLLMRuntime without a cache server address", func() {
	ctx := context.Background()

	var rt *productionstackv1alpha1.VLLMRuntime
	reconciler := func() *VLLMRuntimeReconciler {
		return &VLLMRuntimeReconciler{Client: k8sClient, Scheme: k8sClient.Scheme()}
	}
	settle := func() {
		// Each reconcile performs one step, so run enough of them to settle.
		for range 8 {
			_, err := reconciler().Reconcile(ctx, reconcile.Request{
				NamespacedName: client.ObjectKeyFromObject(rt),
			})
			Expect(err).NotTo(HaveOccurred())
		}
	}
	deployment := func() (*appsv1.Deployment, error) {
		dep := &appsv1.Deployment{}
		err := k8sClient.Get(ctx, client.ObjectKeyFromObject(rt), dep)
		return dep, err
	}
	condition := func() *metav1.Condition {
		got := &productionstackv1alpha1.VLLMRuntime{}
		Expect(k8sClient.Get(ctx, client.ObjectKeyFromObject(rt), got)).To(Succeed())
		return meta.FindStatusCondition(
			got.Status.Conditions, productionstackv1alpha1.ConditionLMCacheConfigured,
		)
	}
	update := func(edit func(*productionstackv1alpha1.VLLMRuntimeSpec)) {
		got := &productionstackv1alpha1.VLLMRuntime{}
		Expect(k8sClient.Get(ctx, client.ObjectKeyFromObject(rt), got)).To(Succeed())
		edit(&got.Spec)
		Expect(k8sClient.Update(ctx, got)).To(Succeed())
	}

	BeforeEach(func() {
		rt = &productionstackv1alpha1.VLLMRuntime{}
		readSample(sampleRuntimeFile, rt)
		rt.Name = "host-guard"
		rt.Spec.StorageConfig.Enabled = false
		DeferCleanup(func() {
			_ = k8sClient.Delete(ctx, rt)
			if dep, err := deployment(); err == nil {
				_ = k8sClient.Delete(ctx, dep)
			}
		})
	})

	It("creates no engines until the address is set", func() {
		rt.Spec.LMCacheConfig.Multiprocess.Host = ""
		Expect(k8sClient.Create(ctx, rt)).To(Succeed())
		settle()

		_, err := deployment()
		Expect(apierrors.IsNotFound(err)).To(BeTrue(), "Deployment created without an address")
		Expect(condition()).NotTo(BeNil())
		Expect(condition().Status).To(Equal(metav1.ConditionFalse))
		Expect(condition().Reason).To(Equal(productionstackv1alpha1.ReasonMultiprocessHostMissing))

		update(func(spec *productionstackv1alpha1.VLLMRuntimeSpec) {
			spec.LMCacheConfig.Multiprocess.Host = "tcp://cacheserver"
		})
		settle()
		dep, err := deployment()
		Expect(err).NotTo(HaveOccurred())
		Expect(kvTransferConfigArg(dep.Spec.Template.Spec.Containers[0].Args)).
			To(ContainSubstring(`"lmcache.mp.host":"tcp://cacheserver"`))
		Expect(condition().Status).To(Equal(metav1.ConditionTrue))
	})

	It("keeps running engines, still scales them, and resumes", func() {
		rt.Spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeInProcess
		rt.Spec.LMCacheConfig.Multiprocess.Host = ""
		Expect(k8sClient.Create(ctx, rt)).To(Succeed())
		settle()
		before, err := deployment()
		Expect(err).NotTo(HaveOccurred())

		By("switching to Multiprocess without an address, along with another change")
		update(func(spec *productionstackv1alpha1.VLLMRuntimeSpec) {
			spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeMultiprocess
			spec.DeploymentConfig.Replicas = 5
			spec.DeploymentConfig.Image.Name = "lmcache/vllm-openai:other"
		})
		settle()
		held, err := deployment()
		Expect(err).NotTo(HaveOccurred())
		Expect(held.Spec.Template).To(Equal(before.Spec.Template), "pod template rolled")
		Expect(*held.Spec.Replicas).To(Equal(int32(5)), "replicas not scaled")
		Expect(condition().Status).To(Equal(metav1.ConditionFalse))

		By("going back to InProcess")
		update(func(spec *productionstackv1alpha1.VLLMRuntimeSpec) {
			spec.LMCacheConfig.Mode = productionstackv1alpha1.LMCacheModeInProcess
		})
		settle()
		resumed, err := deployment()
		Expect(err).NotTo(HaveOccurred())
		Expect(resumed.Spec.Template.Spec.Containers[0].Image).To(HaveSuffix(":other"))
		Expect(condition().Status).To(Equal(metav1.ConditionTrue))

		By("turning LMCache off")
		update(func(spec *productionstackv1alpha1.VLLMRuntimeSpec) {
			spec.LMCacheConfig.Enabled = false
		})
		settle()
		Expect(condition()).To(BeNil())
	})
})
