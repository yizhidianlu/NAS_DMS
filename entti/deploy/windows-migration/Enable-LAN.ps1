param([string]$Root,[string]$ListenIP,[string[]]$AllowedSubnet)
. "$PSScriptRoot/Common.ps1"
$ruleCreated=$false; $changed=$false
try {
    if (-not $Root) { $Root=Split-Path -Parent $PSScriptRoot }
    $Root=(Resolve-Path -LiteralPath $Root).Path
    $state=Set-ComposeContext $Root
    if ($state.status -ne 'verified-local' -or $state.bindIP -ne '127.0.0.1') { throw '请先完成本机验收；已配置内网访问时不重复修改。' }
    $admin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) { throw '请右键 04-Enable-LAN.cmd，选择以管理员身份运行；迁移和启动不需要此权限。' }
    Assert-Docker
    if (-not $ListenIP) { $ListenIP=Read-Host '输入新电脑已固定的科室内网 IPv4 地址' }
    $ip=$null
    if (-not [Net.IPAddress]::TryParse($ListenIP,[ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or $ListenIP -match '^(0\.|127\.|169\.254\.)') { throw '需要有效的本机内网 IPv4 地址。' }
    $octets=$ip.GetAddressBytes()
    if (-not ($octets[0] -eq 10 -or ($octets[0] -eq 172 -and $octets[1] -ge 16 -and $octets[1] -le 31) -or ($octets[0] -eq 192 -and $octets[1] -eq 168))) { throw '仅允许绑定 RFC1918 科室内网地址，不允许绑定公网地址。' }
    if (-not (Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -eq $ListenIP)) { throw '该 IP 不属于本机。' }
    if (-not $AllowedSubnet) { $AllowedSubnet=(Read-Host '允许访问的科室 IPv4 网段 CIDR，多个用逗号分隔（向信息科确认）').Split(',') }
    $AllowedSubnet=@($AllowedSubnet | ForEach-Object { $_.Trim() })
    foreach ($scope in $AllowedSubnet) {
        if ($scope -notmatch '^([0-9.]+)/([0-9]{1,2})$') { throw '请使用明确的 CIDR 网段，例如 172.18.204.0/24，不能填写 Any。' }
        $net=$null; $mask=[int]$Matches[2]
        if (-not [Net.IPAddress]::TryParse($Matches[1],[ref]$net) -or $net.AddressFamily -ne 'InterNetwork' -or $mask -lt 8 -or $mask -gt 32) { throw '允许网段格式错误。' }
    }
    $rule='ENTTI-'+$state.project
    if (Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue) { throw '同名防火墙规则已存在，请先检查现有配置。' }
    $old=Get-Content -LiteralPath "$Root/compose.yml" -Raw -Encoding UTF8
    $new=$old.Replace("127.0.0.1:$($state.port):80","${ListenIP}:$($state.port):80")
    if ($new -eq $old) { throw '绑定地址与预期不符，停止修改。' }
    New-NetFirewallRule -Name $rule -DisplayName "ENT-TI 科室访问 $($state.port)" -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $ListenIP -LocalPort $state.port -RemoteAddress $AllowedSubnet -Profile Domain,Private | Out-Null
    $ruleCreated=$true
    Write-Utf8 "$Root/compose.yml" $new
    $changed=$true
    Invoke-Compose @('up','-d','--pull','never')
    Wait-Health $state.port $ListenIP
    $state.bindIP=$ListenIP
    Write-Utf8 "$Root/migration.json" ($state | ConvertTo-Json)
    Write-Host "内网地址：http://${ListenIP}:$($state.port)。请在另一台科室电脑实测；Public 网络配置不会放行。" -ForegroundColor Green
} catch {
    if ($changed) { Write-Utf8 "$Root/compose.yml" $old; try { Invoke-Compose @('up','-d','--pull','never') } catch {} }
    if ($ruleCreated) { Remove-NetFirewallRule -Name $rule }
    Write-Host $_.Exception.Message -ForegroundColor Red; exit 1
}
