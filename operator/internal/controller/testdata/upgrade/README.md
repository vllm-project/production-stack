# Upgrade test data

State left by the operator before `lmCacheConfig.mode` and `CacheServer.spec.mode`
existed (main at `405a2fa`), used by `TestUpgradeFromOperatorWithoutMode` in
`upgrade_test.go`.

- `crds/`: that operator's `VLLMRuntime` and `CacheServer` CRDs, copied from
  `operator/config/crd/bases` at `405a2fa`.
- `objects/`: the custom resources stored under those CRDs. `rt-sample.yaml` and
  `cs-sample.yaml` are that commit's samples; the others are variants of them.
  `rt-sample-inprocess.yaml` sets `mode: InProcess`, which those CRDs prune.
  `cs-legacy.yaml` is `cs-sample.yaml` under another name.
- `rendered/`: the Deployment and Service that operator renders for each object
  (`deploymentFor*` and `serviceFor*` at `405a2fa`, owner references removed).

To regenerate `rendered/`, check out `405a2fa`, create each object in `objects/`
against `crds/` with envtest, and write out what `deploymentForVLLMRuntime`,
`serviceForVLLMRuntime`, `deploymentForCacheServer` and `serviceForCacheServer`
return for it.
