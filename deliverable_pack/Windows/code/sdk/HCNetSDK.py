# sdk/HCNetSDK.py
from ctypes import *
import platform

# Windows 专用
WINDOWS = platform.system() == "Windows"
assert WINDOWS, "此版本仅支持 Windows"

fun_ctype = WINFUNCTYPE

# ==================== 关键结构体 ====================

class NET_DVR_USER_LOGIN_INFO(Structure):
    _fields_ = [
        ("sDeviceAddress", c_char * 129),
        ("byUseTransport", c_byte),
        ("wPort", c_ushort),
        ("sUserName", c_char * 64),
        ("sPassword", c_char * 64),
        ("cbLoginResult", c_void_p),
        ("pUser", c_void_p),
        ("bUseAsynLogin", c_int),
        ("byProxyType", c_byte),
        ("byUseUTCTime", c_byte),
        ("byLoginMode", c_byte),
        ("byHttps", c_byte),
        ("iProxyID", c_long),
        ("byVerifyMode", c_byte),
        ("byRes2", c_byte * 119),
    ]

class NET_DVR_DEVICEINFO_V40(Structure):
    _fields_ = [
        ("struDeviceV30", c_ubyte * 592),
        ("bySupportLock", c_byte),
        ("byRetryLoginTime", c_byte),
        ("byPasswordLevel", c_byte),
        ("byProxyType", c_byte),
        ("dwSurplusLockTime", c_ulong),
        ("byCharEncodeType", c_byte),
        ("bySupportDev5", c_byte),
        ("byLoginMode", c_byte),
        ("byRes2", c_byte * 253),
    ]

# 预览参数
class NET_DVR_PREVIEWINFO(Structure):
    _fields_ = [
        ("lChannel", c_long),
        ("dwStreamType", c_ulong),    # 0=主码流
        ("dwLinkMode", c_ulong),      # 0=TCP
        ("hPlayWnd", c_void_p),       # None = 不解码
        ("bBlocked", c_ulong),        # 1=阻塞
        ("bPassbackRecord", c_ulong),
        ("byPreviewMode", c_ubyte),
        ("byStreamID", c_ubyte * 32),
        ("byProtoType", c_ubyte),
        ("byRes1", c_ubyte),
        ("dwDisplayBufNum", c_ulong),
        ("byRes", c_ubyte * 216),
    ]

# 心跳配置
class NET_DVR_LOCAL_CHECK_DEV(Structure):
    _fields_ = [
        ("dwCheckOnlineTimeout", c_ulong),  # ms
        ("dwCheckOnlineNetFailMax", c_ulong),
    ]

# 透传输入
class NET_DVR_XML_CONFIG_INPUT(Structure):
    _fields_ = [
        ("dwSize", c_ulong),
        ("lpRequestUrl", c_void_p),
        ("dwRequestUrlLen", c_ulong),
        ("lpInBuffer", c_void_p),
        ("dwInBufferSize", c_ulong),
        ("dwRecvTimeOut", c_ulong),
        ("byForceEncrpt", c_ubyte),
        ("byRes", c_ubyte * 31),
    ]

class NET_DVR_XML_CONFIG_OUTPUT(Structure):
    _fields_ = [
        ("dwSize", c_ulong),
        ("lpOutBuffer", c_void_p),
        ("dwOutBufferSize", c_ulong),
        ("lpStatusBuffer", c_void_p),
        ("dwStatusSize", c_ulong),
        ("dwReturnedXMLSize", c_ulong),
        ("byRes", c_ubyte * 8),
    ]

# ==================== 录像相关结构体 ====================

# 时间结构
class NET_DVR_TIME(Structure):
    _fields_ = [
        ("dwYear", c_ulong),
        ("dwMonth", c_ulong),
        ("dwDay", c_ulong),
        ("dwHour", c_ulong),
        ("dwMinute", c_ulong),
        ("dwSecond", c_ulong),
    ]

# 录像查找条件
class NET_DVR_STREAM_INFO(Structure):
    _fields_ = [
        ("dwSize", c_ulong),
        ("dwChannel", c_ulong),
        ("byTransProtocol", c_ubyte),
        ("byRes", c_ubyte * 3),
    ]

class NET_DVR_FILECOND_V50(Structure):
    _fields_ = [
        ("lChannel", c_long),
        ("dwFileType", c_ulong),
        ("dwIsLocked", c_ulong),
        ("dwUseCardNo", c_ulong),
        ("struStartTime", NET_DVR_TIME),
        ("struStopTime", NET_DVR_TIME),
        ("byDrawFrame", c_ubyte),
        ("byFindType", c_ubyte),
        ("byQuickSearch", c_ubyte),
        ("bySpecialFindInfoType", c_ubyte),
        ("dwVehicleInfo", c_ulong),
        ("byRes2", c_ubyte * 32),
        ("struStreamID", NET_DVR_STREAM_INFO),
        ("byNeedCard", c_ubyte),
        ("byCardType", c_ubyte),
        ("byCardMode", c_ubyte),
        ("byIsLocked", c_ubyte),
        ("byRes", c_ubyte * 44),
    ]

# 录像文件信息
class NET_DVR_FINDDATA_V50(Structure):
    _fields_ = [
        ("sFileName", c_char * 256),
        ("struStartTime", NET_DVR_TIME),
        ("struStopTime", NET_DVR_TIME),
        ("dwFileSize", c_ulong),
        ("byLocked", c_ubyte),
        ("byRes1", c_ubyte * 3),
        ("struStreamID", NET_DVR_STREAM_INFO),
        ("byRes2", c_ubyte * 60),
    ]

# 按时间下载参数
class NET_DVR_PLAYCOND(Structure):
    _fields_ = [
        ("dwChannel", c_ulong),
        ("struStartTime", NET_DVR_TIME),
        ("struStopTime", NET_DVR_TIME),
        ("byDrawFrame", c_ubyte),
        ("byStreamType", c_ubyte),
        ("byStreamID", c_ubyte * 32),
        ("byRes", c_ubyte * 31),
    ]

# 按时间回放参数
class NET_DVR_VOD_PARA_V50(Structure):
    _fields_ = [
        ("dwSize", c_ulong),
        ("struIDInfo", NET_DVR_STREAM_INFO),
        ("hWnd", c_void_p),
        ("struBeginTime", NET_DVR_TIME),
        ("struEndTime", NET_DVR_TIME),
        ("byDrawFrame", c_ubyte),
        ("byVODReplayMode", c_ubyte),
        ("byDownload", c_ubyte),
        ("byRes", c_ubyte * 61),
    ]

# ==================== 常量定义 ====================

# 查找状态
NET_DVR_ISFINDING = 1000
NET_DVR_FILE_SUCCESS = 1000
NET_DVR_FILE_NOFIND = 1001
NET_DVR_NOMOREFILE = 1002

# 回放控制命令
NET_DVR_PLAYSTART = 1
NET_DVR_PLAYSTOP = 2
NET_DVR_PLAYPAUSE = 3
NET_DVR_PLAYRESTART = 4
NET_DVR_PLAYFAST = 5
NET_DVR_PLAYSLOW = 6
NET_DVR_PLAYNORMAL = 7
NET_DVR_PLAYFRAME = 8
NET_DVR_PLAYSTARTAUDIO = 9
NET_DVR_PLAYSTOPAUDIO = 10
NET_DVR_PLAYAUDIOVOLUME = 11
NET_DVR_PLAYSETPOS = 12
NET_DVR_PLAYGETPOS = 13
NET_DVR_PLAYGETTIME = 14
NET_DVR_PLAYGETFRAME = 15
NET_DVR_GETTOTALFRAMES = 16
NET_DVR_GETTOTALTIME = 17
NET_DVR_THROWBFRAME = 20
NET_DVR_SETSPEED = 24
NET_DVR_KEEPALIVE = 25
NET_DVR_PLAYSETTIME = 26
NET_DVR_PLAYGETTOTALLEN = 27
NET_DVR_PLAY_FORWARD = 29
NET_DVR_PLAY_REVERSE = 30
NET_DVR_SET_TRANS_TYPE = 32

# 回调类型
ExceptionCallBack = fun_ctype(None, c_ulong, c_long, c_long, c_void_p)
RealDataCallBack = fun_ctype(None, c_long, c_ulong, POINTER(c_ubyte), c_ulong, c_void_p)
MSGCallBack = fun_ctype(c_bool, c_long, c_void_p, c_void_p, c_ulong, c_void_p)