# Remote state backend using S3 + DynamoDB for state locking.
#
# BOOTSTRAP: Before first `terraform init`, create these resources manually:
#   1. S3 bucket:    aws s3api create-bucket --bucket algo-trading-terraform-state --region us-east-1
#   2. Versioning:   aws s3api put-bucket-versioning --bucket algo-trading-terraform-state --versioning-configuration Status=Enabled
#   3. Encryption:   aws s3api put-bucket-encryption --bucket algo-trading-terraform-state --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms"},"BucketKeyEnabled":true}]}'
#   4. Block public: aws s3api put-public-access-block --bucket algo-trading-terraform-state --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
#   5. DynamoDB:     aws dynamodb create-table --table-name algo-trading-terraform-lock --attribute-definitions AttributeName=LockID,AttributeType=S --key-schema AttributeName=LockID,KeyType=HASH --billing-mode PAY_PER_REQUEST --region us-east-1

terraform {
  backend "s3" {
    bucket         = "algo-trading-terraform-state"
    key            = "production/terraform.tfstate"
    region         = "us-east-1"
    encrypt        = true
    dynamodb_table = "algo-trading-terraform-lock"
  }
}
