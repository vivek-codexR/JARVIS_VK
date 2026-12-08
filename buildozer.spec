[app]

title = VYRa
package.name = jarvisassistant
package.domain = org.jarvis

source.dir = .
source.include_exts = py,json,png,jpg,kv

version = 1.8.4

requirements = python3,kivy,pyjnius

orientation = portrait
fullscreen = 0

android.api = 35
android.minapi = 24
android.ndk = 29
android.build_tools_version = 35.0.0
android.skip_update = True
android.archs = arm64-v8a,armeabi-v7a

android.accept_sdk_license = True

android.permissions = INTERNET,RECORD_AUDIO,POST_NOTIFICATIONS,FOREGROUND_SERVICE,FOREGROUND_SERVICE_MICROPHONE

services = vyraservice:service.py:foreground:sticky:foregroundServiceType=microphone

p4a.fork = kivy
p4a.branch = develop

[buildozer]

log_level = 2
warn_on_root = 1
