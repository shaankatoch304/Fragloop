# Build the Android app (Fragloop Mobile) as a signed APK.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\build_android.ps1
param(
    [string]$VersionName = '1.0.5',
    [int]$VersionCode = 6
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$sdk = $env:ANDROID_HOME
if (-not $sdk) { $sdk = $env:ANDROID_SDK_ROOT }
if (-not $sdk) { $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$androidJar = Join-Path $sdk 'platforms\android-35\android.jar'
$buildTools = Join-Path $sdk 'build-tools\35.0.0'
if (-not (Test-Path $androidJar)) { throw "Android SDK platform 35 not found under $sdk" }
if (-not (Test-Path (Join-Path $buildTools 'aapt2.exe'))) { throw "Android build-tools 35.0.0 not found under $sdk" }

$work = Join-Path $root 'build\android'
$gen = Join-Path $work 'gen'
$classes = Join-Path $work 'classes'
$dex = Join-Path $work 'dex'
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $gen, $classes, $dex, (Join-Path $root 'release') | Out-Null

$aapt2 = Join-Path $buildTools 'aapt2.exe'
$d8 = Join-Path $buildTools 'd8.bat'
$zipalign = Join-Path $buildTools 'zipalign.exe'
$apksigner = Join-Path $buildTools 'apksigner.bat'
$manifest = Join-Path $root 'android\AndroidManifest.xml'
$resDir = Join-Path $root 'android\res'
$resZip = Join-Path $work 'res.zip'
$baseApk = Join-Path $work 'base.apk'

& $aapt2 compile --dir $resDir -o $resZip
if ($LASTEXITCODE -ne 0) { throw 'aapt2 compile failed' }

& $aapt2 link -o $baseApk -I $androidJar --manifest $manifest -R $resZip `
    --java $gen --auto-add-overlay --min-sdk-version 29 --target-sdk-version 35 `
    --version-code $VersionCode --version-name $VersionName
if ($LASTEXITCODE -ne 0) { throw 'aapt2 link failed' }

$sources = @(Get-ChildItem -Path (Join-Path $root 'android\src'), $gen -Recurse -Filter *.java |
    ForEach-Object { $_.FullName })
$javacArgs = @('--release', '11', '-nowarn', '-encoding', 'UTF-8',
    '-classpath', $androidJar, '-d', $classes) + $sources
& javac @javacArgs
if ($LASTEXITCODE -ne 0) { throw 'javac failed' }

$classesJar = Join-Path $work 'classes.jar'
& jar --create --file $classesJar -C $classes .
if ($LASTEXITCODE -ne 0) { throw 'jar failed' }

& $d8 --release --min-api 29 --lib $androidJar --output $dex $classesJar
if ($LASTEXITCODE -ne 0) { throw 'd8 failed' }

# Add the dex into the resource APK; aapt2 link only writes resources.
$dexFile = Join-Path $dex 'classes.dex'
$addDex = @"
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'a', zipfile.ZIP_DEFLATED) as z:
    z.write(sys.argv[2], 'classes.dex')
"@
$addDex | python - $baseApk $dexFile
if ($LASTEXITCODE -ne 0) { throw 'adding classes.dex failed' }

$aligned = Join-Path $work 'aligned.apk'
& $zipalign -f -p 4 $baseApk $aligned
if ($LASTEXITCODE -ne 0) { throw 'zipalign failed' }

$keystore = Join-Path $root 'android\debug.keystore'
# JDK 26 prints native-access warnings on stderr; hide them and trust $LASTEXITCODE.
function Invoke-Native([scriptblock]$block, [string]$what) {
    $script:ErrorActionPreference = 'Continue'
    & $block *> $null
    $code = $LASTEXITCODE
    $script:ErrorActionPreference = 'Stop'
    if ($code -ne 0) { throw "$what failed" }
}
if (-not (Test-Path $keystore)) {
    Invoke-Native {
        & keytool -genkeypair -v -keystore $keystore -storepass android `
            -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 `
            -validity 10000 -dname 'CN=Fragloop Debug,O=Fragloop,C=IN'
    } 'keytool'
}

$outApk = Join-Path $root "release\Fragloop-Mobile-$VersionName.apk"
Invoke-Native {
    & $apksigner sign --ks $keystore --ks-pass pass:android `
        --key-pass pass:android --out $outApk $aligned
} 'apksigner sign'
Invoke-Native { & $apksigner verify $outApk } 'apksigner verify'

Get-Item $outApk | Select-Object Name,
    @{ n = 'KB'; e = { [math]::Round($_.Length / 1KB, 1) } }
