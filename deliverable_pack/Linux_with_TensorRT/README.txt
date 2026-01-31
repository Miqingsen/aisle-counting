此目录下是专门为Linux系统下且具有NVIDIA CUDA支持的环境而进一步导出的使用TensorRT的模型与相关代码文件。
engines中是根据之前640与1280输入大小模型分别导出的两个.engine文件，相当于之前的两个.onnx文件。
tensorrt_whls中是TensorRT运行时必要库tensorrt的whl格式库文件，该库不能直接通过pip安装，只能通过NVIDIA官方提供的包来安装。这里预先提供了从NVIDIA官网下载并提取出的CUDA版本为12.x的对应文件，具体内容可以查看该目录下的README.txt。另一个新增的依赖库为pycuda，可直接通过pip install pycuda安装。注意一定要确保这两个库安装成功。
此部分只在Linux系统中可用。
开发过程中使用的环境如下：
 - 操作系统：Ubuntu 24.04
 - Python 版本：Python 3.11
 - CUDA 版本：CUDA 12.8
 - AI 框架：Pytorch 2.0.0
 - pycuda版本： 2025.1.2
在上述环境下是可用的。