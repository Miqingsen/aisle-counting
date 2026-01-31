import os
import csv
from datetime import datetime

class CSVLogger:
    def __init__(self, output_dir, max_rows_per_file=1000):
        """
        初始化 CSVLogger
        :param output_dir: CSV 文件保存的文件夹
        :param max_rows_per_file: 每个 CSV 文件的最大行数
        """
        self.output_dir = output_dir
        self.max_rows_per_file = max_rows_per_file
        self.current_file_index = 0
        self.current_file_path = self._get_new_file_path()
        self.current_row_count = 0

        # 创建输出目录（如果不存在）
        os.makedirs(self.output_dir, exist_ok=True)

        # 写入 CSV 文件头
        self._write_header()

    def _get_new_file_path(self):
        """生成新的 CSV 文件路径"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return os.path.join(self.output_dir, f"{timestamp}.csv")

    def _write_header(self):
        """写入 CSV 文件头"""
        with open(self.current_file_path, mode='w', newline='', encoding='utf-8') as file:
            writer = csv.writer(file)
            writer.writerow(["记录时间", "正向穿过", "反向穿过", "净穿过"])

    def log(self, pos_count, back_count):
        """
        保存一帧处理得到的计数到 CSV 文件
        :param pos_count: 正向计数
        :param back_count: 反向计数
        """
        crossed_pigs = pos_count - back_count
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # 写入数据
        with open(self.current_file_path, mode='a', newline='', encoding='utf-8') as file:
            writer = csv.writer(file)
            writer.writerow([current_time, pos_count, back_count, crossed_pigs])
        
        self.current_row_count += 1
        
        # 检查是否超过最大行数，若超过则创建新文件
        if self.current_row_count >= self.max_rows_per_file:
            self.current_file_index += 1
            self.current_file_path = self._get_new_file_path()
            self.current_row_count = 0
            self._write_header()  # 写入新文件头
