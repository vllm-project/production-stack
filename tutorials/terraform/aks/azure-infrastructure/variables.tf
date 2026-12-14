variable "resource_group_location" {
  type        = string
  default     = "eastus"
  description = "Location of the resource group."
}

variable "resource_group_name_prefix" {
  type        = string
  default     = "rg"
  description = "Prefix of the resource group name that's combined with a random ID so name is unique in your Azure subscription."
}

variable "node_count" {
  type        = number
  description = "The initial quantity of nodes for the node pool."
  default     = 1
}

variable "msi_id" {
  type        = string
  description = "The Managed Service Identity ID. Set this value if you're running this example using Managed Identity as the authentication method."
  default     = null
}

variable "username" {
  type        = string
  description = "The admin username for the new cluster."
  default     = "azureadmin"
}

variable "azure_kube_config" {
  type        = string
  description = "azure cluster kubeconfig file path"
  default     = "../azurek8s"
}

variable "enable_blob_csi_driver" {
  type        = bool
  description = "Enable the Azure Blob Storage CSI driver on the AKS cluster."
  default     = true
}

variable "enable_acr" {
  type        = bool
  description = "Provision an Azure Container Registry and grant the AKS kubelet identity AcrPull."
  default     = false
}

variable "acr_sku" {
  type        = string
  description = "SKU for the optional Azure Container Registry (Basic, Standard, or Premium)."
  default     = "Standard"
}

variable "enable_model_storage" {
  type        = bool
  description = "Provision an Entra-ID-authenticated Azure Blob Storage account and 'models' container for model weights."
  default     = false
}

variable "model_storage_namespace" {
  type        = string
  description = "Kubernetes namespace for the Workload Identity ServiceAccount granted Storage Blob Data Reader."
  default     = "default"
}

variable "model_storage_service_account" {
  type        = string
  description = "Kubernetes ServiceAccount name for the Workload Identity granted Storage Blob Data Reader."
  default     = "vllm-workload-identity"
}
