# dmgbuild の設定。窓の大きさ、背景、アイコンの位置を決める。
# 背景の window.tiff は、window.html を 640×400 で 1 倍と 2 倍に撮り、tiffutil -cathidpicheck でまとめたもの。
files = [defines["app"], defines["gone"]]
format = "UDZO"
filesystem = "HFS+"
background = defines["background"]
window_rect = ((240, 160), (640, 428))
default_view = "icon-view"
show_toolbar = show_status_bar = show_tab_view = show_pathbar = show_sidebar = False
icon_size = 128
text_size = 13
icon_locations = {"Install HereScribe.app": (200, 176), "Uninstall HereScribe.app": (440, 176)}
hide_extensions = ["Install HereScribe.app", "Uninstall HereScribe.app"]
