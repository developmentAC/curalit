#!/usr/bin/env bash

configure_curalit_platform() {
    if [ -z "${CURALIT_PLATFORM:-}" ] \
        && [ "${CURALIT_IMAGE:-obonhamcarter/curalit:0.4.4}" = "obonhamcarter/curalit:0.4.4" ]; then
        case "$(uname -s):$(uname -m)" in
            Darwin:arm64|Linux:aarch64|Linux:arm64)
                export CURALIT_PLATFORM=linux/amd64
                ;;
        esac
    fi
}
