安装要求：
1. 必须为Linux系统
2. CUDA版本为12.0-12.9之间，即CUDA版本必须是12.x

确认无误后，根据你当前工作环境中的python版本选择合适的WHL文件进行安装，如python版本为3.11时，应选择tensorrt-10.14.1.48-cp311-none-linux_x86_64.whl

在本目录下执行
pip install tensorrt-10.14.1.48-cp3xx-none-linux_x86_64.whl
即可安装

注意，如果当前CUDA版本不符合要求，可自行到NVIDIA TensorRT官网https://developer.nvidia.com/tensorrt/download/10x中根据你当前的工作环境选择合适的文件下载。