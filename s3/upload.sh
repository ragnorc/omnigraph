#!/bin/bash
# upload.sh LOCALDIR KEYPREFIX : PUT every file under LOCALDIR to the local S3 endpoint, in parallel
set -euo pipefail
src=$1; prefix=$2
cd $src
find . -type f | sed 's#^\./##' | xargs -P 16 -I{} sh -c 'curl -s -f -X PUT -o /dev/null --aws-sigv4 "aws:amz:us-east-1:s3" --user omnigraphci:omnigraphci-secret -H "x-amz-content-sha256: UNSIGNED-PAYLOAD" -T "$1" "http://127.0.0.1:9000/omnigraph-ci/$2/$1" || echo "FAIL $1"' _ {} $prefix
