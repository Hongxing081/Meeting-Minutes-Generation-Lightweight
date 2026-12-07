"""说话人识别（在线聚类版）

思路：
  1. 用 sherpa-onnx 的 CAM++ 说话人嵌入模型，把每一块音频编码成 192 维向量
  2. 与已知说话人的质心做余弦相似度比较：
       - 最高相似度 ≥ threshold → 判为同一人，质心做滑动平均
       - 否则 → 新建说话人（上限 max_speakers）
  3. 纠偏两道：
       - **迟滞**：若上一块的说话人与当前的相似度差距很小，沿用上一块（避免来回跳）
       - **合并**：任意两个质心相似度 ≥ merge_threshold 时自动合并（对抗过分裂）
  4. 输出 1..N 的说话人编号

为什么不用离线 diarization 做实时：
  OfflineSpeakerDiarization 需要整段音频 + 全局聚类，30 分钟会议要算几分钟；
  实时场景只能「边说边判」。会后精修见 tools/diarize.py。

模型（放 .models/speaker/）：
  campplus.onnx        3D-Speaker CAM++ 中文说话人嵌入，约 27 MB
  segmentation.onnx    pyannote 分割模型，约 5.7 MB（离线精修用）
"""

import os

import numpy as np

try:
    import sherpa_onnx as so
except ImportError:  # 没装就降级为单一说话人
    so = None

EMBED_MODEL = "campplus.onnx"

COLORS = ["#014db2", "#1e9e6a", "#d98324", "#7a5af8", "#c2410c", "#0f766e"]


def available(model_dir):
    return os.path.exists(os.path.join(model_dir, EMBED_MODEL))


class SpeakerIdentifier:
    """在线说话人聚类（逐块判定，不依赖整段音频）"""

    def __init__(self, model_dir, threshold=0.62, merge_threshold=0.78,
                 max_speakers=6, num_threads=2):
        if so is None:
            raise RuntimeError("未安装 sherpa-onnx")
        path = os.path.join(model_dir, EMBED_MODEL)
        if not os.path.exists(path):
            raise RuntimeError(f"缺少说话人模型: {path}")
        self.extractor = so.SpeakerEmbeddingExtractor(
            so.SpeakerEmbeddingExtractorConfig(model=path, num_threads=num_threads)
        )
        self.sample_rate = 16000
        self.threshold = threshold
        self.merge_threshold = merge_threshold
        self.max_speakers = max_speakers
        self.centroids = []   # 每个说话人的平均嵌入
        self.counts = []      # 参与平均的块数
        self.last = 0         # 上一块的说话人（1-based，0 表示无）
        self.last_emb = None

    @staticmethod
    def _l2(vec):
        v = np.asarray(vec, dtype="float32")
        n = float(np.linalg.norm(v))
        return v / n if n > 1e-9 else v

    def embed(self, samples):
        stream = self.extractor.create_stream()
        stream.accept_waveform(self.sample_rate, samples)
        stream.input_finished()
        return self._l2(self.extractor.compute(stream))

    def _merge_close(self):
        """把过于相似的两个质心合并，避免同一人被拆成多个"""
        changed = True
        while changed and len(self.centroids) > 1:
            changed = False
            n = len(self.centroids)
            for i in range(n):
                for j in range(i + 1, n):
                    sim = float(np.dot(self.centroids[i], self.centroids[j]))
                    if sim >= self.merge_threshold:
                        ci, cj = self.counts[i], self.counts[j]
                        merged = self._l2(
                            (self.centroids[i] * ci + self.centroids[j] * cj) / (ci + cj)
                        )
                        self.centroids[i] = merged
                        self.counts[i] = ci + cj
                        del self.centroids[j]
                        del self.counts[j]
                        changed = True
                        break
                if changed:
                    break

    def identify(self, samples):
        """返回 1..N 的说话人编号"""
        emb = self.embed(samples)

        if not self.centroids:
            self.centroids.append(emb)
            self.counts.append(1)
            self.last, self.last_emb = 1, emb
            return 1

        sims = [float(np.dot(emb, c)) for c in self.centroids]
        best = int(np.argmax(sims))

        # 迟滞：与上次说话人相似度接近最高值时，沿用上次（避免逐块抖动）
        if self.last and 1 <= self.last <= len(self.centroids):
            last_sim = sims[self.last - 1]
            if last_sim >= self.threshold and sims[best] - last_sim < 0.05:
                best = self.last - 1

        if sims[best] >= self.threshold:
            n = self.counts[best]
            self.centroids[best] = self._l2((self.centroids[best] * n + emb) / (n + 1))
            self.counts[best] = n + 1
            spk = best + 1
        elif len(self.centroids) < self.max_speakers:
            self.centroids.append(emb)
            self.counts.append(1)
            spk = len(self.centroids)
        else:
            spk = best + 1

        self._merge_close()
        # 合并后编号可能变化，重新定位
        spk = int(np.argmax([float(np.dot(emb, c)) for c in self.centroids])) + 1
        self.last, self.last_emb = spk, emb
        return spk

    @property
    def speaker_count(self):
        return len(self.centroids)


def speaker_meta(max_speakers=6):
    return [
        {"id": i + 1, "name": f"发言人{i + 1}", "color": COLORS[i % len(COLORS)]}
        for i in range(max_speakers)
    ]
