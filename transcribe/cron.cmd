chcp 65001 >nul
call .env.%COMPUTERNAME%.cmd
set PYTHONIOENCODING=utf-8
call ..\.venv\Scripts\activate.bat
@echo on

::call python t_directory.py K:\vkshare\CallRec       --script t_gigaam_blocks.py 2>&1 
::call python t_directory.py K:\vkshare\SmartRecorder --script t_gigaam_blocks.py 2>&1 

cd ..
call python all_good\scan_transcribe.py "%TR_DIR_1%" --absolute-time 2>&1
call python all_good\scan_transcribe.py "%TR_DIR_2%" --absolute-time 2>&1
call python all_good\scan_transcribe.py "%TR_DIR_3%" --absolute-time 2>&1
call python all_good\scan_transcribe.py "%TR_DIR_4%" --absolute-time 2>&1
