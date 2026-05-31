# 云端持续发文迁移说明

## 推荐方案

当前这套 X 长文自动发文依赖：

- Firefox 已登录的账号状态
- Firefox profile
- Selenium 浏览器自动化
- 本地 Python 运行环境

所以最稳的云端方案是：

- 使用 Windows 云主机
- 安装 Firefox
- 把项目代码和 Firefox profile 一起迁过去
- 在云主机上长期运行调度器

不建议直接迁到纯 Linux 无头环境，因为你现在的长文发送是走 X Article 网页编辑器，并且包含：

- 上传封面图
- 图片裁剪后点击 `Apply`
- 最后点击 `Publish`

这套流程更适合 Windows 云主机 + Firefox 图形界面。

## 我已经给你准备好的文件

- 项目打包脚本：
  - `scripts/build_cloud_bundle.py`
- 云端启动脚本：
  - `scripts/start_cloud_scheduler.bat`

## 第一步：在本机生成迁移包

在项目根目录运行：

```bash
python scripts/build_cloud_bundle.py
```

它会生成 3 个文件到：

- `output/cloud_bundle/`

包括：

- 项目压缩包
- Firefox profile 压缩包
- 一个 manifest 说明文件

## 第二步：准备云主机

推荐：

- Windows Server 2022
- 或 Windows 11 云桌面 / VPS

云主机需要安装：

- Python 3.12
- Firefox

## 第三步：把文件传到云主机

需要传这几个东西：

- 项目压缩包
- Firefox profile 压缩包
- manifest 文件

## 第四步：在云主机上解压

建议解压到：

- `C:\\MoneyPrinterV2`

再把 Firefox profile 解压到例如：

- `C:\\CloudFirefoxProfile\\xr7nevsu.default-release`

## 第五步：修改云主机上的配置

打开：

- `C:\\MoneyPrinterV2\\config.json`

确认这些字段：

- `firefox_profile`
  - 改成云主机上的 profile 路径
- `firefox_binary_path`
  - 如果为空，一般也可以
  - 如果 Firefox 不是默认安装路径，再手动写上

## 第六步：安装依赖

在云主机项目目录运行：

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

## 第七步：先手动测试

先测试一篇长文：

```bash
venv\Scripts\python.exe scripts\manage_scheduler.py post-article-now
```

确认这几个点：

- Firefox 能正常打开
- X 账号还是登录状态
- 能进入 `compose/articles`
- 能上传封面
- 能点击 `Apply`
- 能最终点击 `Publish`

## 第八步：启动长期调度

直接运行：

```bash
scripts\start_cloud_scheduler.bat
```

或者：

```bash
venv\Scripts\python.exe scripts\run_scheduler_service.py
```

## 第九步：设置开机自启

推荐在 Windows 任务计划程序里设置：

- 触发器：开机时
- 动作：运行
  - `C:\\MoneyPrinterV2\\scripts\\start_cloud_scheduler.bat`

这样云主机重启后会自动继续发文。

## 重要提醒

- 云主机不要自动睡眠
- Firefox 不要退出登录
- 如果 X 弹出安全验证，需要你远程登录云主机手动处理一次
- 如果你本机关机，云主机上的服务不会受影响

## 结论

要实现真正的“关机后还继续发文”，核心不是改一行代码，而是：

- 把浏览器自动化搬到 Windows 云主机
- 把登录态一起搬过去
- 让调度器在云主机长期运行
