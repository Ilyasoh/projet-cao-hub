# Cree le raccourci Bureau "Projet CAO - Demarrer" vers le lanceur .bat
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut('C:\Users\jaaid\Desktop\Projet CAO - Demarrer.lnk')
$lnk.TargetPath = 'C:\Users\jaaid\Desktop\Projet_CAO\platform_pc\Demarrer_Projet_CAO.bat'
$lnk.WorkingDirectory = 'C:\Users\jaaid\Desktop\Projet_CAO\platform_pc'
$lnk.Description = 'Projet CAO - plateforme locale (double-clic pour demarrer)'
$lnk.Save()
Write-Output 'RACCOURCI_OK'
