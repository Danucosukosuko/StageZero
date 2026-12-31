#!/bin/sh
# Compila el demonio (ARMv7 estatico) y el APK, sin Gradle.
# Necesita: Python 3 con "pip install ziglang", un JDK 11 o mas nuevo y ANDROID_HOME
# con "build-tools;35.0.0" y "platforms;android-34".
set -e
cd "$(dirname "$0")"
BT="${ANDROID_HOME:?falta ANDROID_HOME}/build-tools/35.0.0"
PLAT="$ANDROID_HOME/platforms/android-34/android.jar"
B=build
rm -rf $B && mkdir -p $B/gen $B/cls $B/apk/lib/armeabi-v7a

python3 -m ziglang cc -target arm-linux-musleabi -mcpu=cortex_a9 -Os -static -s \
    -Wall -Wextra -Wno-unused-result -o daemon/stagezerod daemon/stagezerod.c
# Android solo extrae lo que se llama lib*.so; por dentro es un ejecutable normal.
cp daemon/stagezerod $B/apk/lib/armeabi-v7a/libstagezerod.so

"$BT/aapt2" compile --dir app/res -o $B/res.zip
"$BT/aapt2" link -o $B/base.apk -I "$PLAT" --manifest app/AndroidManifest.xml --java $B/gen $B/res.zip
javac -nowarn -Xlint:-options -source 8 -target 8 -bootclasspath "$PLAT" -d $B/cls \
    $(find app/java $B/gen -name '*.java')
"$BT/d8" --release --min-api 17 --lib "$PLAT" --output $B/apk $(find $B/cls -name '*.class')
cp $B/base.apk $B/sin_firmar.apk
(cd $B/apk && zip -qr ../sin_firmar.apk classes.dex lib)
"$BT/zipalign" -f 4 $B/sin_firmar.apk $B/alineado.apk
# Sin clave propia se crea una. Guardala: con otra distinta, Android no deja actualizar la app.
[ -f stagezero.jks ] || keytool -genkeypair -keystore stagezero.jks -storetype PKCS12 -storepass stagezero \
    -alias stagezero -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=StageZero"
"$BT/apksigner" sign --ks stagezero.jks --ks-pass pass:stagezero --ks-key-alias stagezero \
    --min-sdk-version 17 --v1-signing-enabled true --out StageZero.apk $B/alineado.apk
rm -rf $B StageZero.apk.idsig
echo "Listo: StageZero.apk"
