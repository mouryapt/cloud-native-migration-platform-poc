output "cluster_name" {
  description = "Name of the GKE cluster"
  value       = google_container_cluster.main.name
}

output "cluster_endpoint" {
  description = "Endpoint of the GKE cluster"
  value       = google_container_cluster.main.endpoint
  sensitive   = true
}

output "cluster_ca_certificate" {
  description = "CA certificate of the GKE cluster"
  value       = google_container_cluster.main.master_auth[0].cluster_ca_certificate
  sensitive   = true
}

output "cluster_location" {
  description = "Location of the GKE cluster"
  value       = google_container_cluster.main.location
}

output "node_pool_name" {
  description = "Name of the GKE node pool"
  value       = google_container_node_pool.main.name
}

output "network_name" {
  description = "Name of the VPC network"
  value       = google_compute_network.main.name
}

output "subnet_name" {
  description = "Name of the subnet"
  value       = google_compute_subnetwork.main.name
}

output "migration_bucket_name" {
  description = "Name of the Cloud Storage bucket for migration artifacts"
  value       = google_storage_bucket.migration_artifacts.name
}

output "migration_bucket_url" {
  description = "URL of the Cloud Storage bucket"
  value       = google_storage_bucket.migration_artifacts.url
}

output "kubeconfig_command" {
  description = "Command to update kubeconfig for the GKE cluster"
  value       = "gcloud container clusters get-credentials ${google_container_cluster.main.name} --region ${var.region} --project ${var.project_id}"
}

output "workload_identity_pool" {
  description = "Workload identity pool for GKE"
  value       = "${var.project_id}.svc.id.goog"
}
