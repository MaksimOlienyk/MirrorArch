#!/bin/sh

if wpctl get-volume @DEFAULT_AUDIO_SOURCE@ | grep -q MUTED; then
    echo '{"text":"","tooltip":"Microphone muted","class":"muted"}'
else
    echo '{"text":"","tooltip":"Microphone on","class":"active"}'
fi
