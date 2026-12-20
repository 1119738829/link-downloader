"""仅用站点元数据接口。不收集外部脚本、网络后端或机器上的 yt-dlp 插件。"""
hiddenimports = ['yt_dlp.compat._legacy', 'yt_dlp.compat._deprecated',
                 'yt_dlp.utils._legacy', 'yt_dlp.utils._deprecated']
excludedimports = ['youtube_dl', 'youtube_dlc', 'yt_dlp_plugins', 'devscripts']
