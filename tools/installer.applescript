-- dmg の中の「Install HereScribe」。install-mac.sh を裏で動かし、進み具合を窓に出す。
on run
	set japanese to (user locale of (system info)) starts with "ja"
	set here to POSIX path of (path to me) & "Contents/Resources/"
	set logFile to do shell script "/usr/bin/mktemp -t herescribe-install"
	if japanese then
		set names to {"準備中", "プログラムの部品をダウンロード中（1/4）", "音声認識のモデルをダウンロード中（2/4・約10GB）", "校正・文書のAIを準備中（3/4・10〜20GB）", "動作を確認中（4/4）"}
		set noteText to "終わると画面が開きます。閉じると中断し、次は続きから始まります。"
	else
		set names to {"Getting ready", "Downloading parts (1/4)", "Downloading speech models (2/4, about 10 GB)", "Preparing the AI model (3/4, 10-20 GB)", "Checking that it works (4/4)"}
		set noteText to "HereScribe opens when this is done. You can stop and continue later."
	end if
	set progress total steps to 4
	set progress completed steps to 0
	set progress description to item 1 of names
	set progress additional description to noteText
	set worker to do shell script "/bin/bash " & quoted form of (here & "install-mac.sh") & " " & quoted form of (here & "program.zip") & " >" & quoted form of logFile & " 2>&1 </dev/null & echo $!"
	try
		repeat while alive(worker)
			delay 2
			set stage to (do shell script "/usr/bin/grep -c '^\\[[1-4]/4\\]' " & quoted form of logFile & " || true") as integer
			set lastLine to do shell script "/usr/bin/tail -n 1 " & quoted form of logFile
			set progress description to item (stage + 1) of names
			if stage > 0 then set progress completed steps to stage - 1
			if stage = 3 and lastLine ends with "%" then
				set progress additional description to lastLine & "  " & noteText
			else
				set progress additional description to noteText
			end if
		end repeat
	on error number -128
		do shell script "/usr/bin/pkill -P " & worker & "; /bin/kill " & worker & " || true"
		return
	end try
	set ending to do shell script "/usr/bin/tail -n 6 " & quoted form of logFile
	if ending contains "導入が終わりました。" then
		set progress completed steps to 4
		do shell script "/bin/rm -f " & quoted form of logFile
		return
	end if
	activate
	if japanese then
		display alert "導入が止まりました" message ending & return & return & "もう一度開くと、続きから始まります。" as critical
	else
		display alert "Installation stopped" message ending & return & return & "Open this again to continue." as critical
	end if
end run

on alive(worker)
	try
		do shell script "/bin/kill -0 " & worker
		return true
	end try
	return false
end alive
