-- dmg の中の「Uninstall HereScribe」。何が消えるかを見せ、選んでもらってから uninstall.sh を動かす。
use framework "AppKit"
use scripting additions
property japanese : true

on run
	set japanese to (user locale of (system info)) starts with "ja"
	set tool to "/bin/bash " & quoted form of (POSIX path of (path to me) & "Contents/Resources/uninstall.sh")
	set facts to paragraphs of (do shell script tool & " --show")
	activate
	if fact(facts, "installed") is "" then
		inform(inWords("HereScribeは入っていません", "HereScribe is not installed"), "")
		return
	end if
	set {choice, notes, ollama} to chooseFrom(facts)
	if not choice then return
	set options to " --remove"
	if notes then set options to options & " --notes"
	if ollama then set options to options & " --ollama"
	set progress total steps to -1
	set progress description to inWords("アンインストール中", "Uninstalling")
	set progress additional description to ""
	set outcome to do shell script tool & options & " 2>&1 || true"
	set remains to ""
	repeat with one in paragraphs of outcome
		if one starts with "left=" then set remains to remains & linefeed & (text 6 thru -1 of one)
	end repeat
	set progress total steps to 1
	set progress completed steps to 1
	set progress description to ""
	-- 後ろに「アンインストール中」の窓を残さない
	repeat with one in (current application's NSApp's |windows|() as list)
		(one's orderOut:(missing value))
	end repeat
	activate
	if remains is not "" then
		inform(inWords("一部が残りました", "Some items remain"), text 2 thru -1 of remains)
	else if notes then
		inform(inWords("アンインストール完了", "Uninstalled"), inWords("ノートと音声はゴミ箱の中", "Notes and audio are in the Trash."))
	else if fact(facts, "notes") is not "0" then
		inform(inWords("アンインストール完了", "Uninstalled"), inWords("残したノート：", "Notes kept in: ") & fact(facts, "data"))
	else
		inform(inWords("アンインストール完了", "Uninstalled"), "")
	end if
end run

on inWords(ja, en)
	if japanese then return ja
	return en
end inWords

on fact(facts, name)
	repeat with one in facts
		if one starts with (name & "=") then
			if length of one is (length of name) + 1 then return ""
			return text ((length of name) + 2) thru -1 of one
		end if
	end repeat
	return ""
end fact

on inform(title, detail)
	set box to current application's NSAlert's alloc()'s init()
	box's setMessageText:title
	box's setInformativeText:detail
	box's addButtonWithTitle:(inWords("閉じる", "Close"))
	box's runModal()
end inform

-- 1 つの窓で選ぶ。何も選ばなければ、ノートも Ollama も残る。
on chooseFrom(facts)
	set box to current application's NSAlert's alloc()'s init()
	box's setMessageText:(inWords("HereScribeをアンインストール", "Uninstall HereScribe"))
	set amount to fact(facts, "size")
	box's setInformativeText:(inWords("プログラムと音声認識のモデルを消去（" & amount & " GB）", "Removes the program and speech models (" & amount & " GB)"))
	box's addButtonWithTitle:(inWords("アンインストール", "Uninstall"))
	set cancel to box's addButtonWithTitle:(inWords("キャンセル", "Cancel"))
	set go to item 1 of (box's buttons() as list)
	go's setHasDestructiveAction:true
	-- Return キーでは消さない
	go's setKeyEquivalent:""
	cancel's setKeyEquivalent:return
	set wide to 360
	set rows to {}
	set noteCount to fact(facts, "notes")
	set audio to fact(facts, "audio")
	if noteCount is not "0" or audio is not "" then
		set whereText to fact(facts, "data")
		if audio is not "" then set whereText to whereText & linefeed & (do shell script "/usr/bin/dirname " & quoted form of audio)
		set end of rows to {"notes", inWords("ノート" & noteCount & "件と音声もゴミ箱へ", "Also move " & noteCount & " notes and the audio to the Trash"), whereText}
	end if
	if fact(facts, "ollama") is not "" then
		set end of rows to {"ollama", inWords("OllamaとAIのモデルも消去（" & fact(facts, "ollama_size") & " GB）", "Also remove Ollama and its AI models (" & fact(facts, "ollama_size") & " GB)"), fact(facts, "ollama_models") & linefeed & inWords("ほかのソフトからも使えなくなる", "Other apps will not be able to use them either")}
	end if
	set panel to current application's NSStackView's alloc()'s init()
	panel's setOrientation:1
	panel's setAlignment:5
	panel's setSpacing:4
	set boxes to {}
	set tall to 0
	repeat with entry in rows
		set tick to current application's NSButton's checkboxWithTitle:(item 2 of entry) target:(missing value) action:(missing value)
		set small to current application's NSTextField's wrappingLabelWithString:(my tidy(item 3 of entry))
		small's setFont:(current application's NSFont's systemFontOfSize:11)
		small's setTextColor:(current application's NSColor's secondaryLabelColor())
		small's setPreferredMaxLayoutWidth:(wide - 20)
		panel's addArrangedSubview:tick
		panel's addArrangedSubview:small
		panel's setCustomSpacing:14 afterView:small
		set end of boxes to {item 1 of entry, tick}
	end repeat
	if rows is not {} then
		(panel's widthAnchor()'s constraintEqualToConstant:wide)'s setActive:true
		panel's layoutSubtreeIfNeeded()
		set fit to panel's fittingSize()
		panel's setFrame:{{0, 0}, {wide, height of fit}}
		box's setAccessoryView:panel
	end if
	set answer to (box's runModal()) as integer
	set picked to {}
	repeat with one in boxes
		if ((item 2 of one)'s state()) as integer is 1 then set end of picked to (item 1 of one) as text
	end repeat
	return {answer is 1000, picked contains "notes", picked contains "ollama"}
end chooseFrom

on tidy(t)
	return do shell script "/usr/bin/printf %s " & quoted form of t & " | /usr/bin/sed \"s#$HOME#~#\"" without altering line endings
end tidy
