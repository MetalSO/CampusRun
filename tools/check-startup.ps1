$parseTokens=$null
$parseErrors=$null
[System.Management.Automation.Language.Parser]::ParseFile('D:\Project\CampusGo\start.ps1',[ref]$parseTokens,[ref]$parseErrors) | Out-Null
$parseErrors | Select-Object Message,@{Name='Line';Expression={$_.Extent.StartLineNumber}} | ConvertTo-Json -Compress
