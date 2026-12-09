output "instance_public_ip" {
  description = "Public IPv4 address of the server (changes if the instance is stopped and started)."
  value       = aws_instance.app.public_ip
}

output "ssh_command" {
  description = "Command to log in over SSH (adjust the key path to your private key)."
  value       = "ssh -i ~/.ssh/<your-private-key> ubuntu@${aws_instance.app.public_ip}"
}

output "backup_bucket_name" {
  description = "Name of the S3 backup bucket."
  value       = aws_s3_bucket.backups.bucket
}

output "app_url" {
  description = "FastAPI app."
  value       = "http://${aws_instance.app.public_ip}:8000"
}

output "prometheus_url" {
  description = "Prometheus UI."
  value       = "http://${aws_instance.app.public_ip}:9090"
}

output "grafana_url" {
  description = "Grafana UI."
  value       = "http://${aws_instance.app.public_ip}:3000"
}
