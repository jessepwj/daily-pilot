"""sched：Daily Pilot 的定时任务——任务清单（jobs）、两个渲染器（launchd = macOS，winsched = Windows 任务计划）、
执行入口（runner）、安装与对齐（scheduler）、setup 的答案处理（answers）、体检（doctor）。

命令行入口是仓库根目录的 full.py，这里只放它调用的实现。包名叫 sched 是设计里定的；它会盖住标准库里同名的 sched（事件调度器），
本项目里没有人用标准库的那个，别在 scripts/ 里 import 标准库 sched。
"""
