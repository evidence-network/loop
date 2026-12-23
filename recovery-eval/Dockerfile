# The image the R4.4 recovery-eval agent runs in on Linux (loop#666): the claude CLI, socat (it bridges the CLI's model calls
# to the runner's API proxy, since the container has no network) and what the fixtures' shell needs. Ubuntu 24.04 like
# the ubuntu-24.04 runner of the workflows, so a venv built on the runner works inside it (ubuntu-latest moves on). Built by recovery-eval.yml and recovery-eval-run.yml:
#   docker build -t recovery-eval-agent recovery-eval
FROM ubuntu:24.04
# A resumed run builds the claude CLI version its frozen.json records.
ARG CLAUDE_VERSION=latest
RUN apt-get update -qq \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends nodejs npm socat curl git python3 python3-venv jq perl ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g "@anthropic-ai/claude-code@$CLAUDE_VERSION"
