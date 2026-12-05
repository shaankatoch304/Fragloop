# Remove Fragloop: the app folder, its data, settings and shortcuts.
#
# Run Uninstall.bat in the Fragloop folder, or:
#   powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1
#
# Recordings and screenshots in Videos\Fragloop are kept unless
# -RemoveRecordings is passed. Videos\Captures is shared with Xbox Game Bar
# and is always left alone.
param(
    [string]$AppDir = $PSScriptRoot,
    [string]$DataDir = (Join-Path $env:LOCALAPPDATA 'Fragloop'),
    [string]$MediaDir = (Join-Path $env:USERPROFILE 'Videos\Fragloop'),
    [string]$SettingsKey = 'HKCU:\Software\Fragloop',
    [string]$RunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
    [string]$RunValue = 'Fragloop',
    [string]$ProcessName = 'Fragloop',
    [string]$StartMenuLnk = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Fragloop.lnk'),
    [string]$DesktopLnk = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Fragloop.lnk'),
    [switch]$RemoveRecordings,
    [switch]$KeepRecordings,
    [switch]$Yes,
    [switch]$Installed,
    [switch]$DryRun
)

$ErrorActionPreference = 'SilentlyContinue'
$failed = New-Object System.Collections.Generic.List[string]

if ([string]::IsNullOrWhiteSpace($AppDir)) { $AppDir = (Get-Location).Path }
$AppDir = $AppDir.TrimEnd('\')

if (-not $Installed -and -not $DryRun -and (Test-Path -LiteralPath (Join-Path $AppDir 'unins000.exe'))) {
    Write-Output 'Fragloop is installed. Use Settings > Apps > Fragloop > Uninstall instead.'
    if (-not $Yes) { Read-Host 'Press Enter to close' | Out-Null }
    exit 1
}

function Show-Action([string]$Text) {
    Write-Output $Text
}

function Remove-Path([string]$Path, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    if (-not (Test-Path -LiteralPath $Path)) { return }
    if ($DryRun) {
        Show-Action "Would remove ${Label}: $Path"
        return
    }
    try {
        Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop
        Show-Action "Removed ${Label}: $Path"
    } catch {
        Show-Action "Could not remove ${Label}: $Path"
        $script:failed.Add($Path)
    }
}

function Remove-PartFiles([string]$Root) {
    if ([string]::IsNullOrWhiteSpace($Root) -or -not (Test-Path -LiteralPath $Root)) { return }
    Get-ChildItem -LiteralPath $Root -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like '*.part.mp4' -or $_.Name -like '*.part.png' } |
        ForEach-Object {
            if ($DryRun) {
                Show-Action "Would remove leftover: $($_.FullName)"
                return
            }
            try {
                Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop
                Show-Action "Removed leftover: $($_.FullName)"
            } catch {
                Show-Action "Could not remove leftover: $($_.FullName)"
                $script:failed.Add($_.FullName)
            }
        }
}

function Remove-RegistryKey([string]$Key) {
    if ([string]::IsNullOrWhiteSpace($Key)) { return }
    if (-not (Test-Path -LiteralPath $Key)) { return }
    if ($DryRun) {
        Show-Action "Would remove registry key: $Key"
        return
    }
    try {
        Remove-Item -LiteralPath $Key -Recurse -Force -ErrorAction Stop
        Show-Action "Removed registry key: $Key"
    } catch {
        Show-Action "Could not remove registry key: $Key"
        $script:failed.Add($Key)
    }
}

function Remove-RunValue {
    if ([string]::IsNullOrWhiteSpace($RunKey) -or [string]::IsNullOrWhiteSpace($RunValue)) { return }
    $value = Get-ItemProperty -LiteralPath $RunKey -Name $RunValue -ErrorAction SilentlyContinue
    if ($null -eq $value) { return }
    if ($DryRun) {
        Show-Action "Would remove startup value: $RunKey\$RunValue"
        return
    }
    try {
        Remove-ItemProperty -LiteralPath $RunKey -Name $RunValue -Force -ErrorAction Stop
        Show-Action "Removed startup value: $RunKey\$RunValue"
    } catch {
        Show-Action "Could not remove startup value: $RunKey\$RunValue"
        $script:failed.Add("$RunKey\$RunValue")
    }
}

if (-not $Yes -and -not $DryRun) {
    $answer = Read-Host 'Remove Fragloop, its data, settings and shortcuts? [y/N]'
    if ($answer -notmatch '^(y|yes)$') {
        Write-Output 'Cancelled.'
        exit 1
    }
}

if ($RemoveRecordings) {
    $deleteMedia = $true
} elseif ($KeepRecordings) {
    $deleteMedia = $false
} elseif ($Yes -or $DryRun) {
    $deleteMedia = $false
} else {
    $answer = Read-Host "Also delete your recordings and screenshots in $MediaDir? [y/N]"
    $deleteMedia = $answer -match '^(y|yes)$'
}

if ($DryRun) {
    Show-Action "Would stop $ProcessName.exe and its ffmpeg children"
} else {
    if (Get-Process -Name $ProcessName -ErrorAction SilentlyContinue) {
        & "$env:SystemRoot\System32\taskkill.exe" /IM "$ProcessName.exe" /F /T | Out-Null
        Start-Sleep -Milliseconds 500
    }
    Get-CimInstance Win32_Process -Filter "Name='ffmpeg.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.ExecutablePath -and (
                $_.ExecutablePath.StartsWith($AppDir + '\', [System.StringComparison]::OrdinalIgnoreCase) -or
                $_.ExecutablePath.StartsWith($DataDir + '\', [System.StringComparison]::OrdinalIgnoreCase)
            )
        } |
        ForEach-Object {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
}

Remove-Path $DataDir 'app data'
Remove-RegistryKey $SettingsKey
Remove-RunValue
Remove-Path $StartMenuLnk 'Start menu shortcut'
Remove-Path (Join-Path (Split-Path -Parent $StartMenuLnk) 'Fragloop') 'Start menu folder'
Remove-Path (Join-Path (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs') 'Fragloop') 'Start menu group'
Remove-Path $DesktopLnk 'desktop shortcut'
if ($env:PUBLIC) {
    Remove-Path (Join-Path $env:PUBLIC 'Desktop\Fragloop.lnk') 'public desktop shortcut'
}
Remove-Path (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\Fragloop.lnk') 'startup shortcut'
Remove-Path (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\Fragloop.lnk') 'taskbar shortcut'

if ($deleteMedia) {
    Remove-Path $MediaDir 'recordings and screenshots'
} else {
    Show-Action "Keeping recordings and screenshots: $MediaDir"
    Remove-PartFiles $MediaDir
}

$legacy = Join-Path $env:USERPROFILE 'Videos\Captures'
if (Test-Path -LiteralPath $legacy) {
    Show-Action "Kept older captures in ${legacy}: Xbox Game Bar uses that folder too."
}

$appExe = Join-Path $AppDir 'Fragloop.exe'
if ($Installed) {
    Show-Action "The uninstaller will remove the installed app files: $AppDir"
} elseif (Test-Path -LiteralPath $appExe) {
    if ($DryRun) {
        Show-Action "Would remove app files: $AppDir"
    } else {
        if (-not $Yes) {
            Read-Host 'Press Enter to remove the Fragloop files and close' | Out-Null
        }
        $batch = Join-Path $env:TEMP ('fragloop-uninstall-' + [guid]::NewGuid().ToString('N') + '.cmd')
        $appForBatch = $AppDir.Replace('%', '%%')
        $lines = @(
            '@echo off',
            'set done=',
            'ping -n 3 127.0.0.1 >nul',
            'for /l %%i in (1,1,10) do (',
            '    if not defined done (',
            ('        rmdir /s /q "' + $appForBatch + '\_internal" 2>nul'),
            ('        del /f /q "' + $appForBatch + '\Fragloop.exe" 2>nul'),
            ('        del /f /q "' + $appForBatch + '\ffmpeg.exe" 2>nul'),
            ('        del /f /q "' + $appForBatch + '\ffprobe.exe" 2>nul'),
            ('        del /f /q "' + $appForBatch + '\uninstall.ps1" 2>nul'),
            ('        del /f /q "' + $appForBatch + '\Uninstall.bat" 2>nul'),
            ('        if not exist "' + $appForBatch + '\Fragloop.exe" if not exist "' + $appForBatch + '\_internal" set done=1'),
            '        if not defined done ping -n 2 127.0.0.1 >nul',
            '    )',
            ')',
            ('rmdir "' + $appForBatch + '" 2>nul'),
            'del /f /q "%~f0"'
        )
        Set-Content -LiteralPath $batch -Value $lines -Encoding ASCII
        Start-Process -FilePath $env:ComSpec -ArgumentList '/d', '/c', ('"' + $batch + '"') -WindowStyle Hidden -WorkingDirectory $env:TEMP
        Show-Action "The Fragloop files will be removed after this window closes: $AppDir"
    }
} else {
    Show-Action "No Fragloop.exe in ${AppDir}; left that folder alone."
}

if ($failed.Count -gt 0) {
    Show-Action ''
    Show-Action 'Some items could not be removed:'
    $failed | ForEach-Object { Show-Action "  $_" }
    if (-not $Yes -and -not $DryRun) {
        Read-Host 'Press Enter to close' | Out-Null
    }
    if (-not $Installed) { exit 1 }
}
Show-Action 'Done.'
