output "github_ci_role_arn" {
  description = "ARN of the GitHub Actions CI role (ECR push)"
  value       = aws_iam_role.github_ci.arn
}

output "github_deploy_role_arn" {
  description = "ARN of the GitHub Actions deploy role (SSM + ECR)"
  value       = aws_iam_role.github_deploy.arn
}

output "oidc_provider_arn" {
  description = "ARN of the GitHub OIDC provider"
  value       = aws_iam_openid_connect_provider.github.arn
}
