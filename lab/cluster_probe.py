"""Smoke-test the three D1 routes through the restricted S3 client."""
import secrets

from write_contract import bucket, connect, put, read

value = secrets.token_bytes(64)
assert put("probe", value) == 200
assert read("probe") == value
result = connect("MOUNT").get_object(Bucket=bucket, Key="probe")
assert result["Body"].read() == value
print("PASS writer=B reader=C mount=proxy")
