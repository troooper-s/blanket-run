"""Quick check that Python can talk to real AWS."""
import boto3

identity = boto3.client("sts").get_caller_identity()
print("Connected to AWS account:", identity["Account"])