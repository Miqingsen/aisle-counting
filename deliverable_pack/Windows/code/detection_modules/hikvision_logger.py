import datetime
import logging
import traceback
import os

class HikvisionLogger:
    """
    海康SDK日志记录器类，用于配置日志和处理异常
    """
    # 异常类型映射字典
    EXCEPTION_TYPE_MAP = {
        0: "无异常",
        1: "连接断开",
        2: "重连成功",
        3: "登录超时",
        4: "设备响应超时",
        5: "网络异常",
        6: "网络恢复",
        # 可以根据实际SDK文档补充更多的异常类型
    }
    
    def __init__(self, log_file='hikvision_error.log', log_level=logging.ERROR):
        """
        初始化日志记录器
        
        参数:
            log_file: 日志文件路径和文件名
            log_level: 日志级别，默认为ERROR
        """
        self.log_file = log_file
        self.log_level = log_level
        self.logger = self._setup_logger()
    
    def _setup_logger(self):
        """
        设置日志记录器配置
        
        返回:
            配置好的logger对象
        """
        # 获取日志目录
        log_dir = os.path.dirname(self.log_file)
        
        # 如果指定了日志目录且目录不存在，则创建目录
        if log_dir and not os.path.exists(log_dir):
            try:
                os.makedirs(log_dir)
                print(f"创建日志目录: {log_dir}")
            except Exception as e:
                print(f"创建日志目录失败: {str(e)}")
        
        # 配置日志记录
        logging.basicConfig(
            level=self.log_level,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            filename=self.log_file
        )
        
        # 获取logger实例
        return logging.getLogger('HikVision')
    
    def get_handle_type(self, handle):
        """
        根据句柄值推测句柄类型
        
        参数:
            handle: 句柄值
            
        返回:
            句柄类型描述
        """
        if handle < 0:
            return "无效句柄"
        # 这里可以根据实际情况添加更多的句柄类型判断逻辑
        # 例如通过句柄范围、应用中的映射关系等
        return "操作句柄"
    
    def comprehensive_exception_cb(self, dwType, lUserID, lHandle, pUser):
        """
        全面的异常回调函数，提供详细的异常信息记录
        
        参数:
            dwType: 异常类型代码
            lUserID: 用户登录句柄
            lHandle: 操作句柄
            pUser: 用户自定义参数
        """
        try:
            # 获取当前时间
            timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
            
            # 获取异常类型描述
            exception_desc = self.EXCEPTION_TYPE_MAP.get(dwType, f"未知异常类型 ({dwType})")
            
            # 获取句柄类型
            handle_type = self.get_handle_type(lHandle)
            
            # 构建详细的异常信息
            error_info = {
                "timestamp": timestamp,
                "exception_type": {
                    "code": dwType,
                    "description": exception_desc
                },
                "user_id": lUserID,
                "handle": {
                    "value": lHandle,
                    "type": handle_type
                },
                "user_param": str(pUser) if pUser else "None"
            }
            
            # 输出到控制台
            print(f"[ERROR] {timestamp} 设备异常:")
            print(f"  - 异常类型: {exception_desc} (代码: {dwType})")
            print(f"  - 用户ID: {lUserID}")
            print(f"  - 操作句柄: {lHandle} ({handle_type})")
            print(f"  - 用户参数: {error_info['user_param']}")
            print("=" * 80)
            
            # 记录到日志文件
            self.logger.error(
                f"设备异常: 类型={exception_desc}({dwType}), "
                f"用户ID={lUserID}, "
                f"操作句柄={lHandle}({handle_type}), "
                f"用户参数={error_info['user_param']}"
            )
            
            # 根据异常类型进行不同的处理
            if dwType == 1:  # 连接断开
                print("[警告] 设备连接已断开，建议执行重连操作")
            elif dwType == 2:  # 重连成功
                print("[信息] 设备重连成功")
            elif dwType in (4, 5):  # 超时或网络异常
                print("[警告] 网络异常或设备响应超时，请检查网络连接")
                
            # 这里可以添加更多的异常处理逻辑，如自动重连、资源清理等
            
        except Exception as e:
            # 确保回调函数自身的异常不会影响程序运行
            print(f"[严重错误] 异常回调函数执行出错: {str(e)}")
            print(traceback.format_exc())
    
    def update_log_config(self, log_file=None, log_level=None):
        """
        更新日志配置
        
        参数:
            log_file: 新的日志文件路径和文件名（可选）
            log_level: 新的日志级别（可选）
        """
        if log_file is not None:
            self.log_file = log_file
        if log_level is not None:
            self.log_level = log_level
        
        # 重新设置logger
        self.logger = self._setup_logger()
        print(f"已更新日志配置: 文件={self.log_file}, 级别={logging.getLevelName(self.log_level)}")


# 默认实例，保持向后兼容
default_logger = HikvisionLogger()

# 导出供外部使用的函数
def setup_logger(log_file='hikvision_error.log', log_level=logging.ERROR):
    """
    设置日志记录器配置（向后兼容）
    
    参数:
        log_file: 日志文件路径和文件名
        log_level: 日志级别，默认为ERROR
    
    返回:
        默认logger实例
    """
    default_logger.update_log_config(log_file, log_level)
    return default_logger.logger

def comprehensive_exception_cb(dwType, lUserID, lHandle, pUser):
    """
    全面的异常回调函数（向后兼容）
    
    参数:
        dwType: 异常类型代码
        lUserID: 用户登录句柄
        lHandle: 操作句柄
        pUser: 用户自定义参数
    """
    default_logger.comprehensive_exception_cb(dwType, lUserID, lHandle, pUser)


def get_handle_type(handle):
    """
    根据句柄值推测句柄类型（向后兼容）
    
    参数:
        handle: 句柄值
        
    返回:
        句柄类型描述
    """
    return default_logger.get_handle_type(handle)


if __name__ == "__main__":
    # 当直接运行此模块时，展示类的用法
    print("海康SDK日志记录器类用法示例：")
    print("=" * 80)
    print("1. 创建日志记录器实例：")
    print("   from detection_modules import hikvision_logger")
    print("   logger = hikvision_logger.HikvisionLogger()")
    print()
    print("2. 自定义配置创建实例：")
    print("   logger = hikvision_logger.HikvisionLogger(")
    print("       log_file='./logs/custom_hikvision.log',")
    print("       log_level=logging.INFO")
    print("   )")
    print()
    print("3. 使用实例方法：")
    print("   # 异常回调")
    print("   logger.comprehensive_exception_cb(1, 12345, 67890, None)")
    print()
    print("4. 更新日志配置：")
    print("   logger.update_log_config(log_file='./new_logs/hikvision.log')")
    print("=" * 80)