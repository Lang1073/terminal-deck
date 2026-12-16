param(
    [switch]$NoVerify,
    [string]$ToolsRoot = '',
    [string]$Keystore = '',
    [string]$KeystorePass = '',
    [string]$KeyAlias = ''
)
# 终端面板 Android 手工构建脚本：aapt2 -> javac -> d8 -> add dex -> zipalign -> apksigner
$ErrorActionPreference = 'Stop'
$ROOT = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ToolsRoot) {
    if ($env:TERMINAL_DECK_TOOLS) { $ToolsRoot = $env:TERMINAL_DECK_TOOLS }
    else { $ToolsRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $ROOT)) 'tools' }
}
$JDK = Join-Path $ToolsRoot 'android\jdk-17.0.12+7'
$BT = Join-Path $ToolsRoot 'android\build-tools\android-14'
$ANDROID_JAR = Join-Path $ToolsRoot 'android\platform-25\android-7.1.1\android.jar'

# 签名配置：可选的本机 android\signing.local.json（不入库），或环境变量 / 参数
$signFile = Join-Path $ROOT 'signing.local.json'
if (Test-Path -LiteralPath $signFile) {
    try {
        $sj = Get-Content -LiteralPath $signFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $Keystore -and $sj.keystore) { $Keystore = [string]$sj.keystore }
        if (-not $KeystorePass -and $sj.keystorePass) { $KeystorePass = [string]$sj.keystorePass }
        if (-not $KeyAlias -and $sj.keyAlias) { $KeyAlias = [string]$sj.keyAlias }
    } catch { throw "signing.local.json 解析失败: $($_.Exception.Message)" }
}
if (-not $Keystore) { $Keystore = $env:TERMINAL_DECK_KEYSTORE }
if (-not $KeystorePass) { $KeystorePass = $env:TERMINAL_DECK_KEYSTORE_PASS }
if (-not $KeyAlias) { $KeyAlias = $env:TERMINAL_DECK_KEY_ALIAS }

if (-not $Keystore) { throw 'keystore not configured: 设置 -Keystore / TERMINAL_DECK_KEYSTORE，或创建 android\signing.local.json' }
$KS = $Keystore
if (-not [System.IO.Path]::IsPathRooted($KS)) { $KS = Join-Path $ROOT $KS }
$KS_PASS = $KeystorePass
$KEY_ALIAS = $KeyAlias

$BUILD = Join-Path $ROOT 'build'
$env:JAVA_HOME = $JDK
$env:PATH = "$JDK\bin;$BT;$env:PATH"

if (!(Test-Path $ANDROID_JAR)) { throw "android.jar not found: $ANDROID_JAR" }
if (!(Test-Path $KS)) { throw "keystore not found: $KS" }
if (-not $KS_PASS) { throw 'keystore password not configured' }
if (-not $KEY_ALIAS) { throw 'key alias not configured' }

foreach ($sub in @('gen', 'classes', 'dex')) {
    $p = Join-Path $BUILD $sub
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
    New-Item -ItemType Directory -Force -Path $p | Out-Null
}
foreach ($f in @('res.zip', 'base.apk', 'classes.jar', 'aligned.apk', 'terminal-deck.apk')) {
    $p = Join-Path $BUILD $f
    if (Test-Path $p) { Remove-Item -Force $p }
}

Write-Host '[1/7] aapt2 compile'
& "$BT\aapt2.exe" compile --dir (Join-Path $ROOT 'res') -o (Join-Path $BUILD 'res.zip')
if ($LASTEXITCODE -ne 0) { throw 'aapt2 compile failed' }

Write-Host '[2/7] aapt2 link'
& "$BT\aapt2.exe" link -o (Join-Path $BUILD 'base.apk') -I $ANDROID_JAR --manifest (Join-Path $ROOT 'AndroidManifest.xml') -R (Join-Path $BUILD 'res.zip') --java (Join-Path $BUILD 'gen') --auto-add-overlay
if ($LASTEXITCODE -ne 0) { throw 'aapt2 link failed' }

Write-Host '[3/7] javac'
$srcFiles = @(Get-ChildItem (Join-Path $ROOT 'src') -Recurse -Filter *.java | ForEach-Object { $_.FullName })
$genFiles = @(Get-ChildItem (Join-Path $BUILD 'gen') -Recurse -Filter *.java | ForEach-Object { $_.FullName })
$jArgs = @('-encoding', 'UTF-8', '-source', '8', '-target', '8', '-bootclasspath', $ANDROID_JAR, '-classpath', $ANDROID_JAR, '-d', (Join-Path $BUILD 'classes')) + $srcFiles + $genFiles
& "$JDK\bin\javac.exe" @jArgs
if ($LASTEXITCODE -ne 0) { throw 'javac failed' }

Write-Host '[4/7] d8'
$classesJar = Join-Path $BUILD 'classes.jar'
& "$JDK\bin\jar.exe" cf $classesJar -C (Join-Path $BUILD 'classes') .
if ($LASTEXITCODE -ne 0) { throw 'jar failed' }
& "$BT\d8.bat" --lib $ANDROID_JAR --min-api 21 --output (Join-Path $BUILD 'dex') $classesJar
if ($LASTEXITCODE -ne 0) { throw 'd8 failed' }
$dexFile = Join-Path $BUILD 'dex\classes.dex'
if (!(Test-Path $dexFile)) { throw 'classes.dex missing' }

Write-Host '[5/7] add classes.dex'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open((Join-Path $BUILD 'base.apk'), 'Update')
try {
    $oldEntry = $zip.GetEntry('classes.dex')
    if ($oldEntry) { $oldEntry.Delete() }
    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $dexFile, 'classes.dex', [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
} finally {
    $zip.Dispose()
}

Write-Host '[6/7] zipalign'
& "$BT\zipalign.exe" -f -p 4 (Join-Path $BUILD 'base.apk') (Join-Path $BUILD 'aligned.apk')
if ($LASTEXITCODE -ne 0) { throw 'zipalign failed' }

Write-Host '[7/7] apksigner'
$outApk = Join-Path $BUILD 'terminal-deck.apk'
& "$BT\apksigner.bat" sign --ks $KS --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" --ks-key-alias $KEY_ALIAS --min-sdk-version 21 --out $outApk (Join-Path $BUILD 'aligned.apk')
if ($LASTEXITCODE -ne 0) { throw 'apksigner sign failed' }
if (-not $NoVerify) {
    & "$BT\apksigner.bat" verify --verbose $outApk
    if ($LASTEXITCODE -ne 0) { throw 'apksigner verify failed' }
}

Write-Host "APK OK: $outApk"
Get-Item $outApk | Select-Object FullName, Length, LastWriteTime
