<#
Σκλήρυνση του υπολογιστή για το οικοσύστημα (ιδιοκτήτης 2026-12-15). Δεν αγγίζει Alpaca, traders ή το .env.

  .\harden_host.ps1                     δείχνει τι θα άλλαζε, δεν αλλάζει τίποτα
  .\harden_host.ps1 -Apply              εφαρμόζει (PowerShell ως διαχειριστής)
  .\harden_host.ps1 -Apply -IncludeGlideX   κλείνει και το ASUS GlideX (σύνδεση κινητού/οθόνης)
  .\harden_host.ps1 -Undo               επαναφέρει ό,τι άλλαξε το script (ως διαχειριστής)

Κάθε -Apply γράφει τις παλιές τιμές στο output\security\harden_host_state_*.json.
Το Controlled Folder Access μένει σκόπιμα εκτός: θα μπλόκαρε την Python να γράφει στον φάκελο Documents.
#>
[CmdletBinding()]
param([switch]$Apply, [switch]$IncludeGlideX, [switch]$Undo)

$ErrorActionPreference = "Stop"
$StateDir = Join-Path $PSScriptRoot "output\security"
$Changes = New-Object System.Collections.ArrayList
$Failures = 0
# εργαλεία ανάπτυξης που δεν χρειάζονται εισερχόμενες συνδέσεις: το Κέντρο Ελέγχου και το Ollama ακούν μόνο στο 127.0.0.1
$DevPrograms = '\\(python[0-9.]*|node|antigravity|code|codex)\.exe$'
$AsrRules = [ordered]@{
    "9e6c4e1f-7d60-472f-ba1a-a39ef669e4b2" = "κλοπή κωδικών από το LSASS"
    "be9ba2d9-53ea-4cdc-84e5-9b1eeee46550" = "εκτελέσιμα από email"
    "d3e037e1-3eb8-44c8-a917-57927947596d" = "JavaScript/VBScript που εκτελεί κατεβασμένο αρχείο"
    "d4f940ab-401b-4efc-aadc-ad5f3c50688a" = "Office που ξεκινά άλλα προγράμματα"
    "e6db77e5-3df2-4cf1-b95a-636979351e5b" = "μόνιμη εγκατάσταση μέσω WMI"
    "b2b3f03d-6a65-4f7b-a9c7-1c7ef74a9ba4" = "ανυπόγραφα εκτελέσιμα από USB"
}
$RemoteAssistance = "HKLM:\SYSTEM\CurrentControlSet\Control\Remote Assistance"

function Test-Admin {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Change([string]$Kind, [string]$Name, $Old, [string]$Text, [scriptblock]$Action) {
    if (-not $Apply) { Write-Host "  θα άλλαζε: $Text"; return }
    try {
        & $Action
        [void]$Changes.Add([pscustomobject]@{ kind = $Kind; name = $Name; old = $Old })
        Write-Host "  έγινε: $Text" -ForegroundColor Green
    } catch {
        $script:Failures++
        Write-Host "  ΑΠΕΤΥΧΕ: $Text - $($_.Exception.Message)" -ForegroundColor Red
    }
}

function Undo-Change($Change) {
    switch ($Change.kind) {
        "firewall_rule" { Enable-NetFirewallRule -Name $Change.name }
        "firewall_log" { Set-NetFirewallProfile -Name $Change.name -LogBlocked $Change.old }
        "account" { Enable-LocalUser -Name $Change.name }
        "network_protection" { Set-MpPreference -EnableNetworkProtection ([int]$Change.old) }
        "asr" {
            if ($null -eq $Change.old) { Remove-MpPreference -AttackSurfaceReductionRules_Ids $Change.name }
            else { Add-MpPreference -AttackSurfaceReductionRules_Ids $Change.name -AttackSurfaceReductionRules_Actions ([int]$Change.old) }
        }
        "remote_assistance" { Set-ItemProperty -Path $RemoteAssistance -Name fAllowToGetHelp -Value ([int]$Change.old) }
        "service" { Set-Service -Name $Change.name -StartupType $Change.old; Start-Service -Name $Change.name }
        "acl" { $item = Get-Item -LiteralPath $Change.name -Force; $acl = $item.GetAccessControl("Access")
                $acl.SetSecurityDescriptorSddlForm($Change.old, "Access"); $item.SetAccessControl($acl) }
        default { throw "άγνωστη αλλαγή: $($Change.kind)" }
    }
}

if (($Apply -or $Undo) -and -not (Test-Admin)) {
    Write-Host "Χρειάζεται PowerShell ως διαχειριστής. Δεν άλλαξε τίποτα." -ForegroundColor Yellow
    exit 2
}
if ($Apply -and $Undo) { Write-Host "Διάλεξε -Apply ή -Undo, όχι και τα δύο."; exit 2 }

if ($Undo) {
    $files = @(Get-ChildItem -Path $StateDir -Filter "harden_host_state_*.json" -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    if ($files.Count -eq 0) { Write-Host "Δεν υπάρχει αλλαγή για αναίρεση."; exit 0 }
    foreach ($file in $files) {
        $failed = 0
        $state = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($change in @($state.changes)) {
            try { Undo-Change $change; Write-Host "  επανήλθε: $($change.kind) $($change.name)" }
            catch { $failed++; Write-Host "  ΑΠΕΤΥΧΕ: $($change.kind) $($change.name) - $($_.Exception.Message)" -ForegroundColor Red }
        }
        if ($failed -eq 0) { Rename-Item -LiteralPath $file.FullName -NewName ($file.Name + ".undone") } else { $Failures += $failed }
    }
    exit ([int]($Failures -gt 0))
}

Write-Host "1. Firewall: εισερχόμενες συνδέσεις σε εργαλεία ανάπτυξης"
$programs = @{}
Get-NetFirewallApplicationFilter | ForEach-Object { $programs[$_.InstanceID] = $_.Program }
foreach ($rule in @(Get-NetFirewallRule -Direction Inbound -Action Allow -Enabled True)) {
    $program = [string]$programs[$rule.InstanceID]
    if ($program -match $DevPrograms -or ($IncludeGlideX -and $program -match '\\GlideX')) {
        $name = $rule.Name
        Invoke-Change "firewall_rule" $name $true "απενεργοποίηση κανόνα '$($rule.DisplayName)' ($program)" { Disable-NetFirewallRule -Name $name }
    }
}
foreach ($fw in @(Get-NetFirewallProfile | Where-Object { "$($_.LogBlocked)" -ne "True" })) {
    $name = $fw.Name
    Invoke-Change "firewall_log" $name "$($fw.LogBlocked)" "καταγραφή μπλοκαρισμένων συνδέσεων ($name)" { Set-NetFirewallProfile -Name $name -LogBlocked True }
}

Write-Host "2. Defender"
$mp = Get-MpPreference
if ([int]$mp.EnableNetworkProtection -ne 1) {
    Invoke-Change "network_protection" "EnableNetworkProtection" ([int]$mp.EnableNetworkProtection) "μπλοκάρισμα κακόβουλων διευθύνσεων για όλα τα προγράμματα" { Set-MpPreference -EnableNetworkProtection Enabled }
}
$current = @{}
$ids = @($mp.AttackSurfaceReductionRules_Ids | Where-Object { $_ }); $actions = @($mp.AttackSurfaceReductionRules_Actions)
for ($i = 0; $i -lt $ids.Count; $i++) { $current["$($ids[$i])".ToLower()] = [int]$actions[$i] }
foreach ($id in $AsrRules.Keys) {
    if ($current[$id] -ne 1) {
        Invoke-Change "asr" $id $current[$id] "μπλοκάρισμα: $($AsrRules[$id])" { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions Enabled }
    }
}

Write-Host "3. Λογαριασμοί και πρόσβαση του παλιού Codex sandbox"
foreach ($user in @(Get-LocalUser | Where-Object { $_.Name -like "CodexSandbox*" -and $_.Enabled })) {
    $name = $user.Name
    Invoke-Change "account" $name $true "απενεργοποίηση λογαριασμού $name" { Disable-LocalUser -Name $name }
}
$group = Get-LocalGroup | Where-Object { $_.Name -eq "CodexSandboxUsers" }
if ($group) {
    foreach ($path in @((Join-Path $env:USERPROFILE "Documents"), (Join-Path $env:USERPROFILE ".claude"))) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $item = Get-Item -LiteralPath $path -Force
        $acl = $item.GetAccessControl("Access")
        $rules = @($acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier]) | Where-Object { $_.IdentityReference.Value -eq $group.SID.Value })
        if ($rules.Count -gt 0) {
            Invoke-Change "acl" $path $acl.GetSecurityDescriptorSddlForm("Access") "αφαίρεση πρόσβασης CodexSandboxUsers από $path (μπορεί να πάρει λίγα λεπτά)" {
                $acl.PurgeAccessRules($group.SID); $item.SetAccessControl($acl) }
        }
    }
}

Write-Host "4. Απομακρυσμένη βοήθεια"
$help = (Get-ItemProperty -Path $RemoteAssistance).fAllowToGetHelp
if ($help -ne 0) {
    Invoke-Change "remote_assistance" "fAllowToGetHelp" $help "κλείσιμο Απομακρυσμένης Βοήθειας" { Set-ItemProperty -Path $RemoteAssistance -Name fAllowToGetHelp -Value 0 }
}

Write-Host "5. ASUS GlideX"
if ($IncludeGlideX) {
    foreach ($service in @(Get-Service -Name "GlideX*" | Where-Object { $_.StartType -ne "Disabled" })) {
        $name = $service.Name
        Invoke-Change "service" $name "$($service.StartType)" "κλείσιμο υπηρεσίας $name" { Set-Service -Name $name -StartupType Disabled; Stop-Service -Name $name -Force }
    }
} else { Write-Host "  δεν αγγίζεται (πρόσθεσε -IncludeGlideX αν δεν συνδέεις κινητό ή δεύτερη οθόνη με αυτό)" }

if (Test-Admin) {
    Write-Host "6. Μόνο για ανάγνωση"
    foreach ($path in @($mp.ExclusionPath) + @($mp.ExclusionProcess) | Where-Object { $_ }) { Write-Host "  εξαίρεση του Defender: $path" -ForegroundColor Yellow }
    $ErrorActionPreference = "Continue"
    & "$env:SystemRoot\System32\manage-bde.exe" -status C:
    $ErrorActionPreference = "Stop"
}

if ($Changes.Count -gt 0) {
    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    $file = Join-Path $StateDir ("harden_host_state_{0}.json" -f (Get-Date -Format "yyyyMMdd_HHmmss"))
    [pscustomobject]@{ applied_at = (Get-Date).ToString("o"); changes = @($Changes) } | ConvertTo-Json -Depth 5 | Out-File -FilePath $file -Encoding utf8
    Write-Host "Παλιές τιμές: $file (αναίρεση με -Undo)"
}
if (-not $Apply) { Write-Host "Δεν άλλαξε τίποτα. Για εφαρμογή: -Apply σε PowerShell ως διαχειριστής." }
exit ([int]($Failures -gt 0))
