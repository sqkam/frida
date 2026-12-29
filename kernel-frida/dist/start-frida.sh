#!/system/bin/sh
cd /data/local/tmp
export FRIDA_BAREBONE_CONFIG=/data/local/tmp/linux-kmod.json
exec /data/local/tmp/frida-server --device barebone -l 127.0.0.1:27042 >> /data/local/tmp/frida-server.log 2>&1
