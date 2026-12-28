FROM rust:1.98.1-trixie
RUN apt-get update && apt-get install -y --no-install-recommends fuse3 python3-boto3 s3fs rclone time && rustup component add rustfmt clippy && useradd -m tester
