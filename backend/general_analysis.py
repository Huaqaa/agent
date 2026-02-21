import json
import pandas as pd
import numpy as np
import logging
from typing import Generator, Callable

logger = logging.getLogger("agent")

def generate_general_data_info(df: pd.DataFrame) -> str:
    """
    為一般資料生成結構化的分析上下文
    通用於所有非報表類型的表格資料
    """
    context_parts = []

    if df is None or df.empty:
        return "資料為空，無法進行分析。"
    
    # === 1. 基本資訊 ===
    rows, cols = df.shape
    context_parts.append("### 資料基本資訊")
    context_parts.append(f"- 資料筆數: {len(df)}")
    context_parts.append(f"- 欄位數量: {len(df.columns)}")
    # context_parts.append(f"- 欄位名稱: {', '.join(df.columns.tolist())}\n")
    
    # === 2. 欄位類型分類 ===
    numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
    non_numeric_cols = df.columns.difference(numeric_cols).tolist()
    datetime_cols = []

    categorical_cols = [c for c in non_numeric_cols if c not in datetime_cols]
    
    for col in non_numeric_cols:
        try:
            sample = df[col].dropna().iloc[:10]
            parsed = pd.to_datetime(sample, errors="coerce")
            if parsed.notna().mean() > 0.7:
                datetime_cols.append(col)
        except Exception:
            continue
    
    context_parts.append("\n### 欄位類型概覽")
    if numeric_cols:
        context_parts.append(f"- 數值型欄位 ({len(numeric_cols)}): {', '.join(map(str, numeric_cols))}")
    if categorical_cols:
        context_parts.append(f"- 類別型欄位 ({len(categorical_cols)}): {', '.join(map(str, categorical_cols))}")
    if datetime_cols:
        context_parts.append(f"- 日期/時間欄位 ({len(datetime_cols)}): {', '.join(map(str, datetime_cols))}")

    # === 3. 缺失值概況 ===
    na_series = df.isna().sum()
    total_na = int(na_series.sum())
    context_parts.append("\n### 缺失值概況")
    if total_na == 0:
        context_parts.append("- 無缺失值。")
    else:
        context_parts.append(f"- 全表總缺失值數量: {total_na}")
        for col, cnt in na_series[na_series > 0].sort_values(ascending=False).items():
            pct = cnt / rows * 100
            context_parts.append(f"  - 欄位 {col}: 缺失 {cnt} 筆（約 {pct:.2f}%）")
    
    # === 4. 數值欄位摘要 ===
    if numeric_cols:
        context_parts.append("\n### 數值欄位統計摘要")
        for col in numeric_cols:
            s = df[col].dropna()
            if s.empty:
                continue
            desc = s.describe()
            skew = s.skew()
            kurt = s.kurtosis()
            context_parts.append(
                f"- {col}: "
                f"count={int(desc['count'])}, "
                f"mean={desc['mean']:.4g}, "
                f"std={desc['std']:.4g}, "
                f"min={desc['min']:.4g}, "
                f"25%={desc['25%']:.4g}, "
                f"50%={desc['50%']:.4g}, "
                f"75%={desc['75%']:.4g}, "
                f"max={desc['max']:.4g}, "
                f"skew={skew:.3f}, "
                f"kurtosis={kurt:.3f}"
            )
    
    # === 5. IQR 異常值偵測 ===
    if numeric_cols:
        context_parts.append("\n### 異常值偵測（IQR 法，僅粗略參考）")
        any_outlier = False
        for col in numeric_cols:
            s = df[col].dropna()
            if len(s) < 5:
                continue
            q1 = s.quantile(0.25)
            q3 = s.quantile(0.75)
            iqr = q3 - q1
            lower = q1 - 1.5 * iqr
            upper = q3 + 1.5 * iqr
            mask = (s < lower) | (s > upper)
            outlier_cnt = int(mask.sum())
            if outlier_cnt > 0:
                any_outlier = True
                pct = outlier_cnt / len(s) * 100
                context_parts.append(
                    f"- {col}: 偵測到約 {outlier_cnt} 筆潛在異常值（約 {pct:.2f}%），"
                    f"界線約為 [{lower:.4g}, {upper:.4g}]。"
                )
        if not any_outlier:
            context_parts.append("- 依 IQR 法，未偵測到明顯異常值。")

    # === 6. 相關性分析（僅數值欄位）===
    if len(numeric_cols) >= 2:
        context_parts.append("\n### 數值欄位相關性（Pearson）")
        corr_matrix = df[numeric_cols].corr()

        # 強相關（|r| > 0.7）
        strong_corr = []
        for i in range(len(numeric_cols)):
            for j in range(i + 1, len(numeric_cols)):
                r = corr_matrix.iloc[i, j]
                if pd.notna(r) and abs(r) > 0.7:
                    strong_corr.append((numeric_cols[i], numeric_cols[j], r))

        if strong_corr:
            context_parts.append("- 強相關組合（|r| > 0.7）:")
            for a, b, r in strong_corr:
                context_parts.append(f"  - {a} vs {b}: r = {r:.3f}")
        else:
            context_parts.append("- 未發現 |r| > 0.7 的強相關組合。")

    # === 7. 進階統計分析（線性回歸 + 殘差 + 異質變異檢定）===
    # 預設：若至少兩個數值欄位，選最後一個為目標變數 y，其餘為 x
    try:
        if len(numeric_cols) >= 2:
            try:
                import statsmodels.api as sm
                from statsmodels.stats.diagnostic import het_breuschpagan, het_white
                has_stats = True
            except Exception:
                has_stats = False
                sm = None
                het_breuschpagan = het_white = None

            if has_stats:
                target_col = numeric_cols[-1]
                feature_cols = [c for c in numeric_cols if c != target_col]

                tmp = df[feature_cols + [target_col]].dropna()
                if len(tmp) >= 10:
                    X = tmp[feature_cols].astype(float)
                    y = tmp[target_col].astype(float)

                    X_const = sm.add_constant(X)
                    model = sm.OLS(y, X_const).fit()

                    r2 = model.rsquared
                    r2_adj = model.rsquared_adj

                    context_parts.append("\n### 線性回歸模型摘要（預設目標變數）")
                    context_parts.append(f"- 目標變數（y）: {target_col}")
                    context_parts.append(f"- 解釋變數（X）: {', '.join(feature_cols)}")
                    context_parts.append(f"- R²: {r2:.4f}")
                    context_parts.append(f"- 調整後 R²: {r2_adj:.4f}")

                    # 係數摘要
                    params = model.params
                    pvalues = model.pvalues
                    context_parts.append("- 迴歸係數與 p-value（含截距項）:")
                    for name in params.index:
                        beta = params[name]
                        p = pvalues[name]
                        context_parts.append(
                            f"  - {name}: beta={beta:.4g}, p={p:.3g}"
                        )

                    # 殘差摘要
                    resid = model.resid
                    context_parts.append("\n### 殘差摘要")
                    context_parts.append(
                        f"- 殘差筆數: {len(resid)}, "
                        f"mean={resid.mean():.4g}, "
                        f"std={resid.std():.4g}, "
                        f"min={resid.min():.4g}, "
                        f"max={resid.max():.4g}"
                    )

                    # Breusch-Pagan test（同方差性檢定）
                    try:
                        bp_lm, bp_pvalue, _, _ = het_breuschpagan(
                            resid, model.model.exog
                        )
                        context_parts.append("\n### 異質變異檢定（heteroscedasticity）")
                        context_parts.append(
                            f"- Breusch–Pagan test: LM={bp_lm:.3f}, p-value={bp_pvalue:.4g}"
                        )
                    except Exception as e:
                        logger.debug(f"BP test 失敗: {e}")

                    # White test（補充）
                    try:
                        white_lm, white_pvalue, _, _ = het_white(
                            resid, model.model.exog
                        )
                        context_parts.append(
                            f"- White test: LM={white_lm:.3f}, p-value={white_pvalue:.4g}"
                        )
                    except Exception as e:
                        logger.debug(f"White test 失敗: {e}")

                else:
                    context_parts.append(
                        "\n### 線性回歸模型摘要\n- 有效數據不足，略過詳細回歸分析。"
                    )
            else:
                context_parts.append(
                    "\n### 進階統計分析\n- 環境中未安裝 statsmodels，略過 OLS 回歸與異質變異檢定。"
                )

    except Exception as e:
        logger.warning(f"進階統計分析失敗: {e}", exc_info=True)
    
    # === 8. 子群與聚類分析（僅作粗略提示）===
    try:
        if numeric_cols:
            try:
                from sklearn.cluster import KMeans
                from sklearn.metrics import silhouette_score
                has_cluster = True
            except Exception:
                has_cluster = False

            if has_cluster:
                X = df[numeric_cols].dropna()
                # 避免資料過大時太慢，最多取前 2000 筆
                if len(X) > 2000:
                    X = X.sample(2000, random_state=42)

                if len(X) >= 20:
                    best_k = None
                    best_score = -1
                    scores = []
                    max_k = min(6, len(X) - 1)
                    for k in range(2, max_k + 1):
                        try:
                            km = KMeans(n_clusters=k, n_init=10, random_state=42)
                            labels = km.fit_predict(X)
                            score = silhouette_score(X, labels)
                            scores.append((k, score))
                            if score > best_score:
                                best_score = score
                                best_k = k
                        except Exception:
                            continue

                    if best_k is not None:
                        context_parts.append("\n### 聚類與子群結構（K-means 粗略檢查）")
                        context_parts.append(
                            f"- K-means 在最佳 k = {best_k} 時的 silhouette score ≈ {best_score:.3f}"
                        )
                        if best_score >= 0.25:
                            context_parts.append(
                                "- 註：silhouette score 大於約 0.25，可能存在具意義的子群結構，可進一步針對不同群組分析。"
                            )
                        else:
                            context_parts.append(
                                "- 註：silhouette score 偏低，資料並未呈現明顯分群結構，多數點分佈較連續。"
                            )
                # 太少點就不做聚類
    except Exception as e:
        logger.warning(f"聚類分析失敗: {e}", exc_info=True)

    return "\n".join(context_parts)

def general_analysis_stream(user_q: str, df: pd.DataFrame, model_name: str, session: dict, run_llm_stream_func: Callable, GENERAL_ANALYSIS_STREAM: str)-> Generator[dict, None, None]:
    """
    一般資料的串流分析
    """
    try:
        yield json.dumps(
            {"type": "progress", "content": "正在分析資料結構..."},
            ensure_ascii=False
        ) + "\n"

        data_info = generate_general_data_info(df)

        yield json.dumps(
            {"type": "progress", "content": "資料摘要生成完成，開始深度分析..."},
            ensure_ascii=False
        ) + "\n"

        session["last_dataframe"] = df
        session["last_data_info"] = data_info
        session["last_action_context"] = {
            "action": "general_analysis",
            "offered_chart": True
        }

        prompt = GENERAL_ANALYSIS_STREAM.format(
            user_question=user_q,
            data_info=data_info
        )

        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=4096, temperature=0.0):
            yield {"type": "text", "content": chunk}
        
        # yield {"type": "chart_suggestion", "processed_data": data_info}
    
    except Exception as e:
        logger.error(f"一般資料分析失敗: {e}", exc_info=True)
        yield {"type": "error", "content": f"分析資料時發生錯誤: {str(e)}"}

