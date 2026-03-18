output "instance_id" {
  description = "ID of the EC2 instance"
  value       = aws_instance.trading_engine.id
}

output "private_ip" {
  description = "Private IP of the EC2 instance"
  value       = aws_instance.trading_engine.private_ip
}
