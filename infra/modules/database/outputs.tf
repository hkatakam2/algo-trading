output "endpoint" {
  description = "RDS endpoint address"
  value       = aws_db_instance.postgres.endpoint
}

output "db_name" {
  description = "Name of the database"
  value       = aws_db_instance.postgres.db_name
}
