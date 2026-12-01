output "resource_group_name" {
  value = azurerm_resource_group.rg.name
}

output "kubernetes_cluster_name" {
  value = azurerm_kubernetes_cluster.k8s.name
}

output "client_certificate" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].client_certificate
  sensitive = true
}

output "client_key" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].client_key
  sensitive = true
}

output "cluster_ca_certificate" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].cluster_ca_certificate
  sensitive = true
}

output "cluster_password" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].password
  sensitive = true
}

output "cluster_username" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].username
  sensitive = true
}

output "host" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config[0].host
  sensitive = true
}

output "kube_config" {
  value     = azurerm_kubernetes_cluster.k8s.kube_config_raw
  sensitive = true
}

output "acr_login_server" {
  description = "Login server for the optional Azure Container Registry."
  value       = var.enable_acr ? azurerm_container_registry.acr[0].login_server : null
}

output "model_storage_account_name" {
  description = "Name of the optional Azure Blob Storage account for model weights."
  value       = var.enable_model_storage ? azurerm_storage_account.models[0].name : null
}

output "model_storage_identity_client_id" {
  description = "Client ID of the Workload Identity user-assigned managed identity granted Storage Blob Data Reader."
  value       = var.enable_model_storage ? azurerm_user_assigned_identity.vllm_model_storage[0].client_id : null
}
