# ============================================================
# PDF / HTML / TXT → Edge TTS
#
# 功能：
# 1. 支援 HTML / PDF / TXT
# 2. 中文逐句切割
# 3. 使用 Edge TTS 轉換成語音
# 4. 每約 1 小時儲存一個 MP3
# 5. TTS 失敗自動重試 3 次
# 6. 三次都失敗則記錄到 tts_failed.txt，繼續處理
# 7. 每一小時一個 MP3，避免整本書只有一個巨大檔案
# 8. 已完成的分段檔案可以保留
# 9. 顯示目前處理進度
#
# 安裝：
# pip install beautifulsoup4 pypdf edge-tts
#
# ============================================================

import asyncio
import os
import re
import edge_tts

from bs4 import BeautifulSoup
from pypdf import PdfReader


# ============================================================
# 設定
# ============================================================

# Edge TTS 語音
VOICE = "zh-TW-HsiaoChenNeural"

# 每個 MP3 目標長度：1 小時
TARGET_SECONDS = 60 * 60

# TTS 失敗最多重試幾次
MAX_RETRIES = 3

# 每句之間等待秒數
SLEEP_BETWEEN_SENTENCES = 0.3

# 每個句子前後增加的靜音
# 注意：這裡只是記錄概念，Edge TTS 本身不直接產生指定秒數的 MP3 靜音。
# 如果要非常精準的靜音，需要另外使用 ffmpeg。
# 目前程式直接串接 TTS audio stream。
PAUSE_BETWEEN_SENTENCES = 0.15


# ============================================================
# 步驟 1：讀取檔案文字
# 支援 HTML / PDF / TXT
# ============================================================

def extract_text_from_file(file_path):

    ext = os.path.splitext(file_path)[1].lower()

    text = ""

    # --------------------------------------------------------
    # HTML
    # --------------------------------------------------------

    if ext in [".html", ".htm"]:

        with open(
            file_path,
            "r",
            encoding="utf-8",
            errors="ignore"
        ) as f:

            soup = BeautifulSoup(
                f.read(),
                "html.parser"
            )

            # 移除不需要的 HTML 標籤
            for script in soup(
                ["script", "style", "meta", "noscript"]
            ):
                script.decompose()

            text = soup.get_text(" ")

    # --------------------------------------------------------
    # PDF
    # --------------------------------------------------------

    elif ext == ".pdf":

        reader = PdfReader(file_path)

        print(f"PDF 共 {len(reader.pages)} 頁")

        for page_number, page in enumerate(
            reader.pages,
            1
        ):

            print(
                f"\r正在讀取 PDF 第 "
                f"{page_number}/{len(reader.pages)} 頁...",
                end=""
            )

            page_text = page.extract_text()

            if page_text:
                text += page_text + "\n"

        print()

    # --------------------------------------------------------
    # TXT
    # --------------------------------------------------------

    elif ext == ".txt":

        try:

            with open(
                file_path,
                "r",
                encoding="utf-8"
            ) as f:

                text = f.read()

        except UnicodeDecodeError:

            print("UTF-8 讀取失敗，改用 Big5...")

            with open(
                file_path,
                "r",
                encoding="big5",
                errors="ignore"
            ) as f:

                text = f.read()

    else:

        raise ValueError(
            "不支援的檔案格式！"
            "僅支援 .html、.htm、.pdf、.txt"
        )

    return text


# ============================================================
# 步驟 2：清洗文字
# ============================================================

def clean_text(text):

    # 統一換行
    text = text.replace("\r\n", "\n")
    text = text.replace("\r", "\n")

    # 移除過多空白
    text = re.sub(r"[ \t]+", " ", text)

    # 過多換行變成一個空格
    text = re.sub(r"\n+", " ", text)

    # 清除頭尾空白
    text = text.strip()

    return text


# ============================================================
# 步驟 3：逐句切分
#
# 增加中文常見標點：
#
# 。！？!?；;
#
# 以及部分 PDF 可能出現的特殊情況
# ============================================================

def split_into_sentences(text):

    text = clean_text(text)

    if not text:
        return []

    # 中文及英文句號、問號、驚嘆號
    #
    # 注意：
    # 這裡仍然不把「）」本身當成句尾，
    # 因為它通常只是括號結束。
    #
    # 真正造成：
    # ）。...
    #
    # 這種文字的原因，很可能是 PDF 本身的文字抽取方式。
    #
    sentences = re.split(
        r"(?<=[。！？!?])\s*",
        text
    )

    result = []

    for sentence in sentences:

        sentence = sentence.strip()

        if sentence:

            result.append(sentence)

    return result


# ============================================================
# 步驟 4：
# 取得單句 TTS 音訊
#
# 這裡會：
# 1. 最多重試 3 次
# 2. 如果完全沒有收到 audio，視為失敗
# ============================================================

async def generate_audio(sentence):

    for attempt in range(1, MAX_RETRIES + 1):

        try:

            communicate = edge_tts.Communicate(
                sentence,
                VOICE
            )

            audio_data = bytearray()

            async for chunk in communicate.stream():

                if chunk["type"] == "audio":

                    audio_data.extend(
                        chunk["data"]
                    )

            # ------------------------------------------------
            # 確認真的有收到音訊
            # ------------------------------------------------

            if len(audio_data) == 0:

                raise RuntimeError(
                    "No audio was received."
                )

            return bytes(audio_data)

        except Exception as e:

            print(
                f"    ⚠️ TTS 失敗 "
                f"({attempt}/{MAX_RETRIES})：{e}"
            )

            # 還有機會就等待後重試
            if attempt < MAX_RETRIES:

                wait_seconds = attempt * 3

                print(
                    f"    等待 "
                    f"{wait_seconds} 秒後重試..."
                )

                await asyncio.sleep(
                    wait_seconds
                )

    return None


# ============================================================
# 步驟 5：
# 儲存一個小時的 MP3
# ============================================================

def get_part_filename(output_dir, part_number):

    return os.path.join(
        output_dir,
        f"part_{part_number:03d}.mp3"
    )


# ============================================================
# 步驟 6：
# 主要 TTS 處理
#
# 每約 1 小時切一個檔案
# ============================================================

async def text_to_mp3(
    sentences,
    output_dir
):

    # --------------------------------------------------------
    # 建立輸出資料夾
    # --------------------------------------------------------

    os.makedirs(
        output_dir,
        exist_ok=True
    )

    total_sentences = len(sentences)

    print()
    print("=" * 60)
    print("開始進行 TTS")
    print("=" * 60)

    print(
        f"總句數：{total_sentences}"
    )

    print(
        f"每個 MP3 目標長度："
        f"{TARGET_SECONDS / 3600:.1f} 小時"
    )

    print(
        f"語音：{VOICE}"
    )

    print("=" * 60)
    print()

    # --------------------------------------------------------
    # 目前分段
    # --------------------------------------------------------

    part_number = 1

    current_file = None

    current_seconds = 0

    current_sentence_count = 0

    # --------------------------------------------------------
    # 估計時間
    #
    # 因為 edge-tts 不會直接告訴我們這段 MP3 有幾秒，
    # 所以這裡使用「文字字數」估算。
    #
    # 這個估算只用來決定何時切檔。
    # 實際 MP3 長度會有些差異。
    # --------------------------------------------------------

    estimated_seconds = 0

    # --------------------------------------------------------
    # 失敗句子
    # --------------------------------------------------------

    failed_sentences = []

    # --------------------------------------------------------
    # 開啟第一個 MP3
    # --------------------------------------------------------

    output_file = get_part_filename(
        output_dir,
        part_number
    )

    print(
        f"建立：{output_file}"
    )

    current_file = open(
        output_file,
        "wb"
    )

    # ========================================================
    # 開始逐句處理
    # ========================================================

    for i, sentence in enumerate(
        sentences,
        1
    ):

        print()
        print(
            f"[{i}/{total_sentences}] "
            f"第 {i} 句"
        )

        print(
            f"文字：{repr(sentence[:80])}"
        )

        # ----------------------------------------------------
        # 估算這句需要多少秒
        #
        # 中文語音大約 4～5 字/秒。
        # 這裡採用 4.5 字/秒作為切檔估算。
        #
        # 這只是估計值，不代表實際音訊時間。
        # ----------------------------------------------------

        character_count = len(
            sentence
        )

        sentence_estimated_seconds = (
            character_count / 4.5
        )

        # ----------------------------------------------------
        # 如果目前檔案已經接近一小時
        # 就在「完整句子」結束後換檔。
        #
        # 注意：
        # 我們不會把一句話切成兩個 MP3。
        # ----------------------------------------------------

        should_switch_file = (

            current_sentence_count > 0

            and

            current_seconds
            + sentence_estimated_seconds
            >= TARGET_SECONDS
        )

        if should_switch_file:

            current_file.close()

            print()
            print(
                "=" * 60
            )

            print(
                f"part_{part_number:03d}.mp3 "
                f"完成"
            )

            print(
                f"估計長度："
                f"{current_seconds / 60:.1f} 分鐘"
            )

            print(
                "=" * 60
            )

            print()

            # 下一個檔案
            part_number += 1

            output_file = get_part_filename(
                output_dir,
                part_number
            )

            print(
                f"建立：{output_file}"
            )

            current_file = open(
                output_file,
                "wb"
            )

            current_seconds = 0

            current_sentence_count = 0

        # ----------------------------------------------------
        # 產生音訊
        # ----------------------------------------------------

        audio_data = await generate_audio(
            sentence
        )

        # ----------------------------------------------------
        # 成功
        # ----------------------------------------------------

        if audio_data is not None:

            current_file.write(
                audio_data
            )

            current_file.flush()

            current_seconds += (
                sentence_estimated_seconds
            )

            current_sentence_count += 1

            print(
                f"    ✓ 成功"
                f"（約 {len(audio_data):,} bytes）"
            )

        # ----------------------------------------------------
        # 三次都失敗
        # ----------------------------------------------------

        else:

            print()
            print(
                f"    ❌ 第 {i} 句最終失敗"
            )

            print(
                f"    內容：{repr(sentence)}"
            )

            failed_sentences.append(
                (
                    i,
                    sentence
                )
            )

        # ----------------------------------------------------
        # 每句稍微休息
        # ----------------------------------------------------

        await asyncio.sleep(
            SLEEP_BETWEEN_SENTENCES
        )

    # ========================================================
    # 關閉最後一個 MP3
    # ========================================================

    if current_file:

        current_file.close()

    # ========================================================
    # 儲存失敗清單
    # ========================================================

    if failed_sentences:

        failed_file = os.path.join(
            output_dir,
            "tts_failed.txt"
        )

        with open(
            failed_file,
            "w",
            encoding="utf-8"
        ) as f:

            for index, sentence in (
                failed_sentences
            ):

                f.write(
                    f"{index}\t{sentence}\n"
                )

        print()
        print("=" * 60)

        print(
            f"⚠️ 共有 "
            f"{len(failed_sentences)} 句轉換失敗"
        )

        print(
            f"失敗清單：{failed_file}"
        )

        print("=" * 60)

    else:

        print()
        print("=" * 60)

        print(
            "✓ 所有句子都成功轉換！"
        )

        print("=" * 60)

    # ========================================================
    # 完成
    # ========================================================

    print()
    print("=" * 60)

    print("全部 TTS 工作完成！")

    print(
        f"共產生 {part_number} 個 MP3 檔案"
    )

    print(
        f"輸出資料夾：{output_dir}"
    )

    print("=" * 60)


# ============================================================
# 步驟 7：
# 主程式
# ============================================================

def main(
    input_file,
    output_dir
):

    try:

        # ----------------------------------------------------
        # 讀取文字
        # ----------------------------------------------------

        print()
        print("=" * 60)
        print("步驟 1：讀取檔案")
        print("=" * 60)

        raw_text = extract_text_from_file(
            input_file
        )

        print(
            f"原始文字長度："
            f"{len(raw_text):,} 字"
        )

        # ----------------------------------------------------
        # 切句
        # ----------------------------------------------------

        print()
        print("=" * 60)
        print("步驟 2：切分句子")
        print("=" * 60)

        sentences = split_into_sentences(
            raw_text
        )

        print(
            f"總共切成："
            f"{len(sentences):,} 句"
        )

        if not sentences:

            print(
                "未在檔案中偵測到有效文字。"
            )

            return

        # ----------------------------------------------------
        # 顯示前幾句，方便檢查 PDF 抽取結果
        # ----------------------------------------------------

        print()
        print("前 5 句：")

        for i, sentence in enumerate(
            sentences[:5],
            1
        ):

            print(
                f"{i}. {repr(sentence)}"
            )

        # ----------------------------------------------------
        # 執行 TTS
        # ----------------------------------------------------

        print()
        print("=" * 60)
        print("步驟 3：開始 TTS")
        print("=" * 60)

        asyncio.run(
            text_to_mp3(
                sentences,
                output_dir
            )
        )

    except KeyboardInterrupt:

        print()
        print()
        print(
            "使用者中止程式。"
        )

        print(
            "已經產生的 MP3 分段會保留。"
        )

    except Exception as e:

        print()
        print("=" * 60)
        print("程式發生錯誤")
        print("=" * 60)

        print(
            f"{type(e).__name__}: {e}"
        )

        print("=" * 60)


# ============================================================
# 程式入口
# ============================================================

if __name__ == "__main__":

    # --------------------------------------------------------
    # 輸入 PDF
    # --------------------------------------------------------

    INPUT_FILE = "diatribe.txt"

    # --------------------------------------------------------
    # 輸出資料夾
    #
    # 最後會產生：
    #
    # 西方哲學史_audio/
    #
    #     part_001.mp3
    #     part_002.mp3
    #     part_003.mp3
    #     ...
    #
    #     tts_failed.txt
    #
    # --------------------------------------------------------

    OUTPUT_DIR = "diatribe"

    main(
        INPUT_FILE,
        OUTPUT_DIR
    )
