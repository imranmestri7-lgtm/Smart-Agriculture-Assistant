"""
AgriSmart - Feature Upgrade 11, Phase 2: Soil Analysis & Crop-Specific Nutrient Engine
Scientifically grounded soil parameter classification and crop-specific nutrient guidance.

Scientific Reference Frameworks (explicitly cited in API payloads):
1. ICAR & Government of India Soil Health Card (SHC) Fertility Ratings:
   - Available Nitrogen (Alkaline KMnO4): Low < 280, Medium/Normal 280-560, High > 560 kg/ha
   - Available Phosphorus (Olsen P): Low < 10, Medium/Normal 10-25, High > 25 kg/ha
   - Available Potassium (1N NH4OAc K): Low < 110, Medium/Normal 110-280, High > 280 kg/ha
   - Organic Carbon (Walkley-Black): Low < 0.50%, Medium/Normal 0.50-0.75%, High > 0.75%
   - Soil pH (1:2 Soil:Water): Acidic < 6.0 (strongly < 5.5), Neutral/Normal 6.0-7.5, Alkaline > 7.5 (strongly > 8.5)
   - Electrical Conductivity (1:2 Soil:Water): Normal <= 1.0 dS/m, High (Elevated Salinity) > 1.0 dS/m
2. NBSS&LUP / MPKV Rahuri Regional Soil Adjustments:
   - Black Cotton Soils (Vertisols): Higher P fixation in calcareous alkaline soils; naturally rich exchangeable K.
   - Sandy / Light Soils: Higher nitrate/potassium leaching; lower CEC requires split organic/nutrient additions.
   - Red / Laterite Soils: Often acidic (<6.0) and OC-deficient; lime + organic matter improves P bioavailability.

Important Guardrails:
- Missing soil parameters (e.g. null Electrical Conductivity) are reported strictly as "Not tested" and never assumed.
- Provides soil improvement practices and nutrient-attention explanations; NEVER outputs fabricated fertilizer dosages.
"""

from utils.seasonal_crop_advisor import normalize_soil_type, SOIL_DISPLAY_INFO


SCIENTIFIC_REFERENCES = [
    {
        "source": "ICAR / Govt. of India Soil Health Card (SHC) Standards",
        "scope": "Available N (kg/ha), Olsen Available P (kg/ha), NH4OAc K (kg/ha), Walkley-Black Organic Carbon (%), Soil pH, and 1:2 EC (dS/m).",
    },
    {
        "source": "NBSS&LUP & MPKV Rahuri Agro-Ecological Guidelines",
        "scope": "Regional Maharashtra Vertisol (Black Cotton), Red Laterite, and Sandy Loam soil interpretation notes & crop pH tolerances.",
    },
]

# Crop-specific agronomic nutrient & pH profiles
CROP_NUTRIENT_PROFILES = {
    "wheat": {
        "display_name": "Wheat",
        "ph_range": (6.0, 7.8),
        "n_demand": "high",
        "p_demand": "high",
        "k_demand": "moderate",
        "ec_max_safe": 2.0,
        "is_legume": False,
        "key_notes": "Requires steady Nitrogen during tillering and Crown Root Initiation (CRI), and Phosphorus for strong root establishment.",
        "stage_notes": {
            "seedling": "During Seedling / CRI stage, adequate Phosphorus promotes deep crown root development and early tillering.",
            "vegetative": "During Vegetative tillering, Nitrogen availability directly governs tiller survival and leaf chlorophyll.",
            "flowering": "At Flowering / Booting, balanced Potassium and Nitrogen support spike fertility and grain filling.",
            "fruiting": "During Grain Filling, Potassium regulates carbohydrate transport into developing wheat grains.",
            "near_harvest": "At Near Harvest maturity, focus shifts to soil moisture conservation and planning post-harvest residue/soil testing.",
        },
    },
    "rice": {
        "display_name": "Rice",
        "ph_range": (5.5, 7.5),
        "n_demand": "high",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 1.5,
        "is_legume": False,
        "key_notes": "Tolerates mildly acidic flooded conditions; sensitive to Zinc/Iron deficiency in high-pH soils and Nitrogen leaching.",
        "stage_notes": {
            "seedling": "In Nursery / Transplanting stage, Organic Carbon and Phosphorus assist rapid root recovery.",
            "vegetative": "During Active Tillering, Nitrogen availability drives productive panicle-bearing tillers.",
            "flowering": "At Panicle Initiation and Flowering, Potassium helps grain setting and disease resistance.",
            "fruiting": "During Milk/Dough grain filling, avoid excess late Nitrogen to prevent lodging and pest attraction.",
        },
    },
    "tomato": {
        "display_name": "Tomato",
        "ph_range": (6.0, 7.5),
        "n_demand": "high",
        "p_demand": "high",
        "k_demand": "high",
        "ec_max_safe": 1.2,
        "is_legume": False,
        "key_notes": "Heavy feeder sensitive to salinity (EC > 1.2 dS/m) and acidic Calcium lockup (blossom-end rot risk).",
        "stage_notes": {
            "seedling": "Phosphorus availability during transplanting establishes vigorous early root biomass.",
            "vegetative": "Balanced Nitrogen and Organic Carbon sustain sturdy stem and foliage canopy before bloom.",
            "flowering": "Phosphorus and Calcium availability (supported by neutral pH) prevent flower drop.",
            "fruiting": "High Potassium demand during fruiting supports fruit size, firmness, and color.",
        },
    },
    "potato": {
        "display_name": "Potato",
        "ph_range": (5.2, 6.8),
        "n_demand": "high",
        "p_demand": "high",
        "k_demand": "high",
        "ec_max_safe": 1.2,
        "is_legume": False,
        "key_notes": "Prefers slightly acidic to neutral pH (5.2–6.8; alkaline pH > 7.5 increases common scab risk) and high Potassium for tuber bulking.",
        "stage_notes": {
            "seedling": "Phosphorus aids early stolon formation and root initiation.",
            "vegetative": "Steady Nitrogen encourages uniform canopy closure for photosynthesis.",
            "flowering": "Tuber initiation overlaps flowering; adequate Potassium and moderate Nitrogen avoid hollow-heart issues.",
            "fruiting": "During Tuber Bulking, Potassium and soil organic structure strongly influence tuber weight and starch quality.",
        },
    },
    "sugarcane": {
        "display_name": "Sugarcane",
        "ph_range": (6.0, 8.0),
        "n_demand": "high",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 1.5,
        "is_legume": False,
        "key_notes": "Long-duration heavy biomass crop extracting substantial N and K; benefits strongly from high Organic Carbon.",
        "stage_notes": {
            "seedling": "At Germination / Sett planting, Phosphorus and compost support early shoot rooting.",
            "vegetative": "During Tillering and Grand Growth, adequate Nitrogen and Organic Carbon drive cane height and girth.",
            "flowering": "During Cane Maturation, Potassium governs sucrose accumulation and stalk strength.",
        },
    },
    "cotton": {
        "display_name": "Cotton",
        "ph_range": (6.0, 8.2),
        "n_demand": "moderate",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 2.5,
        "is_legume": False,
        "key_notes": "Adapted to deep Black Cotton soils; sensitive to Potassium deficiency (leaf reddening) during boll development.",
        "stage_notes": {
            "seedling": "Phosphorus promotes deep taproot establishment in early cotton stands.",
            "vegetative": "Moderate Nitrogen supports branching without excessive vegetative rank growth.",
            "flowering": "At Square / Flowering stage, balanced N and K prevent square and boll shedding.",
            "fruiting": "During Boll Development, Potassium prevents premature leaf reddening and improves fiber strength.",
        },
    },
    "soybean": {
        "display_name": "Soybean",
        "ph_range": (6.0, 7.5),
        "n_demand": "low",
        "p_demand": "high",
        "k_demand": "moderate",
        "ec_max_safe": 1.5,
        "is_legume": True,
        "key_notes": "Legume crop capable of fixing atmospheric Nitrogen; requires Phosphorus, Organic Carbon, and neutral pH for active Rhizobium nodulation.",
        "stage_notes": {
            "seedling": "Neutral pH (6.0–7.5) and available Phosphorus are critical for early Rhizobium root nodulation.",
            "vegetative": "Healthy Organic Carbon sustains soil microbes needed for root nodule activity.",
            "flowering": "Phosphorus and Potassium support profuse pod initiation.",
            "fruiting": "During Pod Filling, Potassium ensures seed weight without overloading Nitrogen.",
        },
    },
    "maize": {
        "display_name": "Maize",
        "ph_range": (5.8, 7.5),
        "n_demand": "high",
        "p_demand": "high",
        "k_demand": "moderate",
        "ec_max_safe": 1.4,
        "is_legume": False,
        "key_notes": "High Nitrogen responsiveness and Zinc sensitivity in high-pH soils; requires steady NPK through tasseling.",
        "stage_notes": {
            "seedling": "Phosphorus deficiency in young Maize shows purple leaf margins and stunted root growth.",
            "vegetative": "Rapid Vegetative V6–V10 growth has steep Nitrogen demand for stalk and ear potential.",
            "flowering": "At Tasseling & Silking, adequate Nitrogen and Potassium preserve pollen viability and cob fill.",
        },
    },
    "chickpea": {
        "display_name": "Chickpea",
        "ph_range": (6.0, 8.0),
        "n_demand": "low",
        "p_demand": "moderate",
        "k_demand": "moderate",
        "ec_max_safe": 1.5,
        "is_legume": True,
        "key_notes": "Nitrogen-fixing Rabi pulse sensitive to high salinity and waterlogged clay; needs Phosphorus for nodulation.",
        "stage_notes": {
            "seedling": "Adequate Phosphorus and soil aeration accelerate early root nodule formation.",
            "flowering": "Moderate Potassium helps retain flowers and convert pods in winter soils.",
        },
    },
    "onion": {
        "display_name": "Onion",
        "ph_range": (6.0, 7.5),
        "n_demand": "moderate",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 1.0,
        "is_legume": False,
        "key_notes": "Shallow-rooted crop very sensitive to salinity (EC > 1.0 dS/m) and reliant on Organic Carbon and Potassium for bulb keeping quality.",
        "stage_notes": {
            "seedling": "Organic Carbon and Phosphorus help shallow roots anchor after transplanting.",
            "vegetative": "Steady Nitrogen drives healthy tubular leaf growth needed for later bulb size.",
            "fruiting": "During Bulb Bulking, Potassium promotes dense bulbs and longer post-harvest storage life.",
        },
    },
    "banana": {
        "display_name": "Banana",
        "ph_range": (6.0, 7.5),
        "n_demand": "high",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 1.0,
        "is_legume": False,
        "key_notes": "Very high Potassium and Organic Carbon feeder; poor tolerance to high salinity (EC > 1.0 dS/m) and waterlogged alkaline soils.",
    },
    "groundnut": {
        "display_name": "Groundnut",
        "ph_range": (6.0, 7.3),
        "n_demand": "low",
        "p_demand": "moderate",
        "k_demand": "moderate",
        "ec_max_safe": 1.5,
        "is_legume": True,
        "key_notes": "Legume oilseed requiring friable soil structure (Organic Carbon) and neutral Calcium-rich pH for pod filling (avoid empty pops).",
    },
    "chili": {
        "display_name": "Chili",
        "ph_range": (6.0, 7.5),
        "n_demand": "moderate",
        "p_demand": "moderate",
        "k_demand": "high",
        "ec_max_safe": 1.2,
        "is_legume": False,
        "key_notes": "Benefits from high Organic Carbon and Potassium for sustained fruit pickings and pungency quality.",
    },
    "sorghum": {
        "display_name": "Sorghum",
        "ph_range": (6.0, 8.2),
        "n_demand": "moderate",
        "p_demand": "moderate",
        "k_demand": "moderate",
        "ec_max_safe": 2.2,
        "is_legume": False,
        "key_notes": "Hardy rainfed/Rabi cereal adapted to black and red soils; benefits from Organic Carbon for drought resilience.",
    },
    "pigeon pea": {
        "display_name": "Pigeon Pea",
        "ph_range": (6.0, 7.8),
        "n_demand": "low",
        "p_demand": "moderate",
        "k_demand": "moderate",
        "ec_max_safe": 1.4,
        "is_legume": True,
        "key_notes": "Deep-rooted pulse crop that fixes soil Nitrogen; responds to Phosphorus and well-aerated Organic Carbon.",
    },
    "green gram": {
        "display_name": "Green Gram",
        "ph_range": (6.2, 7.5),
        "n_demand": "low",
        "p_demand": "moderate",
        "k_demand": "moderate",
        "ec_max_safe": 1.2,
        "is_legume": True,
        "key_notes": "Short-duration N-fixing pulse best suited to neutral pH soils with sufficient Phosphorus.",
    },
}

DEFAULT_CROP_NUTRIENT_PROFILE = {
    "display_name": "General Crop",
    "ph_range": (6.0, 7.5),
    "n_demand": "moderate",
    "p_demand": "moderate",
    "k_demand": "moderate",
    "ec_max_safe": 1.0,
    "is_legume": False,
    "key_notes": "General agricultural crop guidelines using standard ICAR / Soil Health Card fertility thresholds.",
    "stage_notes": {},
}

CROP_ALIASES = {
    "gram": "chickpea",
    "chana": "chickpea",
    "gram / chana": "chickpea",
    "jowar": "sorghum",
    "jowar / sorghum": "sorghum",
    "tur": "pigeon pea",
    "pigeon pea (tur)": "pigeon pea",
    "moong": "green gram",
    "moong / green gram": "green gram",
    "chilli": "chili",
    "chili / pepper": "chili",
    "peanut": "groundnut",
    "groundnut / peanut": "groundnut",
}


def resolve_crop_nutrient_profile(crop_name):
    """Map crop name string safely to its agronomic nutrient profile."""
    if not crop_name or not str(crop_name).strip():
        return None
    cleaned = str(crop_name).strip().lower()
    if cleaned in CROP_ALIASES:
        cleaned = CROP_ALIASES[cleaned]
    if cleaned in CROP_NUTRIENT_PROFILES:
        return CROP_NUTRIENT_PROFILES[cleaned]
    for key, prof in CROP_NUTRIENT_PROFILES.items():
        if key in cleaned:
            return prof
    return {
        **DEFAULT_CROP_NUTRIENT_PROFILE,
        "display_name": str(crop_name).strip(),
        "is_fallback": True,
    }


def normalize_stage_key(growth_stage):
    """Normalize diverse stage strings from crops or plans into canonical stage buckets."""
    if not growth_stage:
        return None
    s = str(growth_stage).strip().lower()
    if any(k in s for k in ("new", "seedling", "sow", "germin", "plant", "nursery")):
        return "seedling"
    if any(k in s for k in ("grow", "vegetative", "tiller")):
        return "vegetative"
    if any(k in s for k in ("flower", "blossom", "tassel", "boot")):
        return "flowering"
    if any(k in s for k in ("fruit", "pod", "grain", "boll", "bulb", "tuber")):
        return "fruiting"
    if any(k in s for k in ("ready", "harvest", "matur")):
        return "near_harvest"
    return None


def _build_soil_context_note(soil_key):
    """Return soil-type-specific regional agronomic interpretation note."""
    notes = {
        "black": "Black Cotton (Vertisol) soil naturally retains high moisture and Calcium/Potassium, but calcareous alkalinity (>7.5 pH) can immobilize Phosphorus and Zinc.",
        "loamy": "Loamy / Alluvial soil balances water retention and drainage, offering steady nutrient availability when Organic Carbon is maintained.",
        "sandy": "Sandy soil has low cation-exchange capacity (CEC) and rapid drainage; Nitrogen and Potassium leach easily unless buffered by compost or split organic practices.",
        "red": "Red / Laterite soil often leans mildly acidic (<6.0 pH) and low in Organic Carbon & Phosphorus; organic matter and pH buffering prevent Phosphorus lockup.",
        "clay": "Heavy Clay soil holds nutrients well but can compact and waterlog, reducing root oxygen and Nitrogen uptake unless drainage & organic tilt are maintained.",
        "silt": "Silt soil holds moisture well but is prone to surface crusting; maintaining Organic Carbon keeps root aeration healthy.",
    }
    return notes.get(soil_key, "Apply soil management practices suited to your field drainage and texture.")


def analyze_soil_record(record, crop_name=None):
    """
    Classify each recorded parameter of a soil_test_records dict into:
    'Low', 'Normal', 'High', or 'Not tested' (never fabricating null fields).
    """
    if not isinstance(record, dict):
        return None

    soil_key = normalize_soil_type(record.get("soil_type")) or (record.get("soil_type") or "")
    soil_meta = SOIL_DISPLAY_INFO.get(soil_key, {})
    crop_profile = resolve_crop_nutrient_profile(crop_name) if crop_name else None

    ph_min, ph_max = crop_profile["ph_range"] if crop_profile else (6.0, 7.5)
    ec_safe_max = crop_profile["ec_max_safe"] if crop_profile else 1.0

    parameters = []

    # 1. Soil pH
    ph = record.get("soil_ph")
    if ph is None:
        parameters.append({
            "key": "soil_ph",
            "label": "Soil pH",
            "value": None,
            "unit": "",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": f"{ph_min:.1f}–{ph_max:.1f}" + (f" ({crop_profile['display_name']})" if crop_profile else " (Neutral)"),
            "interpretation": "Soil pH has not been recorded for this sample.",
        })
    else:
        ph_val = float(ph)
        if ph_val < ph_min:
            ph_status = "Low"
            ph_sub = "Strongly Acidic" if ph_val < 5.5 else "Acidic"
            ph_note = f"pH {ph_val:.2f} is below the target range ({ph_min:.1f}–{ph_max:.1f}); acidic conditions reduce Phosphorus, Calcium, and microbial N-fixation."
        elif ph_val > ph_max:
            ph_status = "High"
            ph_sub = "Strongly Alkaline" if ph_val > 8.5 else "Alkaline"
            ph_note = f"pH {ph_val:.2f} exceeds the target range ({ph_min:.1f}–{ph_max:.1f}); alkaline conditions tie up Phosphorus, Iron, and Zinc."
        else:
            ph_status = "Normal"
            ph_sub = "Optimal / Neutral"
            ph_note = f"pH {ph_val:.2f} falls within the favorable range ({ph_min:.1f}–{ph_max:.1f}) for nutrient availability."

        parameters.append({
            "key": "soil_ph",
            "label": "Soil pH",
            "value": round(ph_val, 2),
            "unit": "",
            "status": ph_status,
            "sub_status": ph_sub,
            "reference_range": f"{ph_min:.1f}–{ph_max:.1f}",
            "interpretation": ph_note,
        })

    # 2. Nitrogen (N) - ICAR SHC
    n_val_raw = record.get("nitrogen_level")
    if n_val_raw is None:
        parameters.append({
            "key": "nitrogen_level",
            "label": "Nitrogen (N)",
            "value": None,
            "unit": "kg/ha",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": "280–560 kg/ha",
            "interpretation": "Available Nitrogen has not been recorded for this sample.",
        })
    else:
        n_val = float(n_val_raw)
        if n_val < 280.0:
            n_status, n_sub = "Low", "Deficient (< 280 kg/ha)"
            n_note = f"Available N ({n_val:.1f} kg/ha) is below the ICAR medium range (280–560 kg/ha), limiting vegetative vigor."
        elif n_val > 560.0:
            n_status, n_sub = "High", "High (> 560 kg/ha)"
            n_note = f"Available N ({n_val:.1f} kg/ha) is above 560 kg/ha; avoid over-applying nitrogenous inputs to prevent lodging or leaching."
        else:
            n_status, n_sub = "Normal", "Medium / Adequate"
            n_note = f"Available N ({n_val:.1f} kg/ha) lies within the ICAR adequate fertility band (280–560 kg/ha)."

        parameters.append({
            "key": "nitrogen_level",
            "label": "Nitrogen (N)",
            "value": round(n_val, 2),
            "unit": "kg/ha",
            "status": n_status,
            "sub_status": n_sub,
            "reference_range": "280–560 kg/ha",
            "interpretation": n_note,
        })

    # 3. Phosphorus (P) - ICAR SHC (Olsen available P)
    p_val_raw = record.get("phosphorus_level")
    if p_val_raw is None:
        parameters.append({
            "key": "phosphorus_level",
            "label": "Phosphorus (P)",
            "value": None,
            "unit": "kg/ha",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": "10–25 kg/ha",
            "interpretation": "Available Phosphorus has not been recorded for this sample.",
        })
    else:
        p_val = float(p_val_raw)
        if p_val < 10.0:
            p_status, p_sub = "Low", "Deficient (< 10 kg/ha)"
            p_note = f"Available P ({p_val:.1f} kg/ha) is below the ICAR medium threshold (10–25 kg/ha Olsen P), limiting early rooting and flowering."
        elif p_val > 25.0:
            p_status, p_sub = "High", "High (> 25 kg/ha)"
            p_note = f"Available P ({p_val:.1f} kg/ha) exceeds 25 kg/ha (ICAR Olsen P scale); avoid unneeded excess Phosphate buildup which can antagonize Zinc uptake."
        else:
            p_status, p_sub = "Normal", "Medium / Adequate"
            p_note = f"Available P ({p_val:.1f} kg/ha) lies within the ICAR medium band (10–25 kg/ha Olsen P)."

        parameters.append({
            "key": "phosphorus_level",
            "label": "Phosphorus (P)",
            "value": round(p_val, 2),
            "unit": "kg/ha",
            "status": p_status,
            "sub_status": n_sub if False else p_sub,
            "reference_range": "10–25 kg/ha (Olsen P)",
            "interpretation": p_note,
        })

    # 4. Potassium (K) - ICAR SHC
    k_val_raw = record.get("potassium_level")
    if k_val_raw is None:
        parameters.append({
            "key": "potassium_level",
            "label": "Potassium (K)",
            "value": None,
            "unit": "kg/ha",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": "110–280 kg/ha",
            "interpretation": "Available Potassium has not been recorded for this sample.",
        })
    else:
        k_val = float(k_val_raw)
        if k_val < 110.0:
            k_status, k_sub = "Low", "Deficient (< 110 kg/ha)"
            k_note = f"Available K ({k_val:.1f} kg/ha) is below 110 kg/ha, reducing drought tolerance, stalk strength, and grain/fruit quality."
        elif k_val > 280.0:
            k_status, k_sub = "High", "High (> 280 kg/ha)"
            k_note = f"Available K ({k_val:.1f} kg/ha) exceeds 280 kg/ha; soil K reserves are rich (common in Maharashtra Vertisols)."
        else:
            k_status, k_sub = "Normal", "Medium / Adequate"
            k_note = f"Available K ({k_val:.1f} kg/ha) lies within the ICAR adequate band (110–280 kg/ha)."

        parameters.append({
            "key": "potassium_level",
            "label": "Potassium (K)",
            "value": round(k_val, 2),
            "unit": "kg/ha",
            "status": k_status,
            "sub_status": k_sub,
            "reference_range": "110–280 kg/ha",
            "interpretation": k_note,
        })

    # 5. Organic Carbon (OC %) - ICAR SHC
    oc_raw = record.get("organic_carbon")
    if oc_raw is None:
        parameters.append({
            "key": "organic_carbon",
            "label": "Organic Carbon",
            "value": None,
            "unit": "%",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": "0.50–0.75%",
            "interpretation": "Organic Carbon has not been recorded for this sample.",
        })
    else:
        oc_val = float(oc_raw)
        if oc_val < 0.50:
            oc_status, oc_sub = "Low", "Low (< 0.50%)"
            oc_note = f"Organic Carbon ({oc_val:.2f}%) is below 0.50%, lowering soil moisture retention, microbial life, and nutrient buffering."
        elif oc_val > 0.75:
            oc_status, oc_sub = "High", "High (> 0.75%)"
            oc_note = f"Organic Carbon ({oc_val:.2f}%) is rich (> 0.75%), supporting healthy microbial cycling and water holding."
        else:
            oc_status, oc_sub = "Normal", "Medium / Adequate"
            oc_note = f"Organic Carbon ({oc_val:.2f}%) falls in the satisfactory ICAR medium range (0.50–0.75%)."

        parameters.append({
            "key": "organic_carbon",
            "label": "Organic Carbon",
            "value": round(oc_val, 2),
            "unit": "%",
            "status": oc_status,
            "sub_status": oc_sub,
            "reference_range": "0.50–0.75%",
            "interpretation": oc_note,
        })

    # 6. Electrical Conductivity (EC dS/m) - Optional; NEVER assumed when null
    ec_raw = record.get("electrical_conductivity")
    if ec_raw is None:
        parameters.append({
            "key": "electrical_conductivity",
            "label": "Electrical Conductivity (EC)",
            "value": None,
            "unit": "dS/m",
            "status": "Not tested",
            "sub_status": "Not tested",
            "reference_range": f"≤ {ec_safe_max:.1f} dS/m",
            "interpretation": "Electrical Conductivity was not tested in this laboratory record (shown as Not tested — no salinity value assumed).",
        })
    else:
        ec_val = float(ec_raw)
        if ec_val > ec_safe_max:
            ec_status = "High"
            ec_sub = "Moderately / Strongly Saline" if ec_val > 2.0 else "Elevated Salinity"
            ec_note = f"EC ({ec_val:.2f} dS/m) exceeds the safe threshold (≤ {ec_safe_max:.1f} dS/m), risking osmotic root stress and reduced water uptake."
        else:
            ec_status = "Normal"
            ec_sub = "Non-saline (Normal)"
            ec_note = f"EC ({ec_val:.2f} dS/m) is within safe non-saline limits (≤ {ec_safe_max:.1f} dS/m)."

        parameters.append({
            "key": "electrical_conductivity",
            "label": "Electrical Conductivity (EC)",
            "value": round(ec_val, 2),
            "unit": "dS/m",
            "status": ec_status,
            "sub_status": ec_sub,
            "reference_range": f"≤ {ec_safe_max:.1f} dS/m",
            "interpretation": ec_note,
        })

    counts = {"Low": 0, "Normal": 0, "High": 0, "Not tested": 0}
    for p in parameters:
        st = p["status"]
        counts[st] = counts.get(st, 0) + 1

    attention_items = [p["key"] for p in parameters if p["status"] in ("Low", "High")]
    if any(p["key"] in ("soil_ph", "electrical_conductivity") and p["status"] in ("Low", "High") for p in parameters) or counts["Low"] >= 2:
        overall_status = "Needs Attention"
    elif len(attention_items) > 0:
        overall_status = "Moderate Balance"
    else:
        overall_status = "Balanced"

    return {
        "record_id": record.get("id"),
        "farm_id": record.get("farm_id"),
        "farm_name": record.get("farm_name"),
        "soil_type": soil_key,
        "soil_display_name": soil_meta.get("display_name", soil_key),
        "soil_context_note": _build_soil_context_note(soil_key),
        "testing_date": record.get("testing_date"),
        "overall_status": overall_status,
        "status_counts": counts,
        "parameters": parameters,
        "references": SCIENTIFIC_REFERENCES,
    }


def generate_crop_nutrient_recommendations(record, crop_name, growth_stage=None, crop_plan=None):
    """
    Generate detailed, farmer-friendly crop-specific nutrient & soil improvement guidance
    grounded strictly in recorded lab values, crop tolerances, soil type, growth stage,
    and crop plan context. Never fabricates missing lab parameters or arbitrary chemical dosages.
    """
    crop_profile = resolve_crop_nutrient_profile(crop_name)
    if not crop_profile:
        return None

    analysis = analyze_soil_record(record, crop_name=crop_profile["display_name"])
    param_map = {p["key"]: p for p in analysis["parameters"]}
    soil_key = analysis["soil_type"]
    stage_key = normalize_stage_key(growth_stage)

    recommendations = []

    # 1. Soil pH assessment vs crop preference
    ph_p = param_map.get("soil_ph")
    if ph_p and ph_p["status"] == "Low":
        practices = [
            "Apply well-decomposed Farmyard Manure (FYM) or compost to buffer root-zone acidity gradually.",
            "For strongly acidic fields (pH < 5.5), consult your local Krishi Vigyan Kendra (KVK) for a soil lime requirement test before sowing.",
            "Avoid acidifying ammonium-heavy amendments until pH moves toward the crop's optimal range.",
        ]
        if soil_key == "red":
            practices.append("In Red/Laterite soils, pairing organic mulch with agricultural lime conditioning prevents Phosphorus tie-up.")
        recommendations.append({
            "parameter": "soil_ph",
            "nutrient_name": "Soil pH (Acidity Management)",
            "status": "Low",
            "priority": "High",
            "indicator": f"Recorded Soil pH is {ph_p['value']} ({ph_p['sub_status']}; {crop_profile['display_name']} prefers {ph_p['reference_range']}).",
            "why_important": f"Acidic soil restricts Phosphorus availability and beneficial microbes (especially critical for {crop_profile['display_name']}) while increasing soluble iron/aluminum stress.",
            "practices": practices,
            "retest_guidance": "Retest soil pH 3–4 months after organic/lime conditioning and prior to the next sowing season.",
        })
    elif ph_p and ph_p["status"] == "High":
        practices = [
            "Incorporate well-rotted FYM, compost, or green manure (e.g., Dhaincha / Sunnhemp) to release mild organic acids near roots.",
            "If soil also shows high sodicity/pH > 8.5, get a laboratory gypsum-requirement evaluation at your local KVK before soil amendment.",
            "Monitor crops for Zinc or Iron interveinal chlorosis, as high pH reduces micronutrient availability.",
        ]
        if crop_profile["display_name"] == "Potato":
            practices.append("For Potato in alkaline soil, maintain consistent organic mulch to help reduce common scab pressure on tubers.")
        recommendations.append({
            "parameter": "soil_ph",
            "nutrient_name": "Soil pH (Alkalinity Management)",
            "status": "High",
            "priority": "High",
            "indicator": f"Recorded Soil pH is {ph_p['value']} ({ph_p['sub_status']}; {crop_profile['display_name']} prefers {ph_p['reference_range']}).",
            "why_important": f"Alkaline soil reduces root uptake of Phosphorus, Zinc, and Iron needed by {crop_profile['display_name']}.",
            "practices": practices,
            "retest_guidance": "Retest soil pH after one cropping cycle or 3–4 months post-amendment.",
        })

    # 2. Electrical Conductivity (if tested)
    ec_p = param_map.get("electrical_conductivity")
    if ec_p and ec_p["status"] == "Not tested":
        recommendations.append({
            "parameter": "electrical_conductivity",
            "nutrient_name": "Electrical Conductivity (Not Tested)",
            "status": "Not tested",
            "priority": "Info",
            "indicator": "Electrical Conductivity (EC) was not recorded in this soil test report.",
            "why_important": f"Salinity directly affects water uptake in {crop_profile['display_name']} (safe limit ≤ {crop_profile['ec_max_safe']:.1f} dS/m). AgriSmart does not assume EC values when untested.",
            "practices": [
                "Include Electrical Conductivity (1:2 EC in dS/m) in your next soil laboratory test, especially if using borewell irrigation.",
            ],
            "retest_guidance": "Request EC measurement during your next pre-season soil sampling.",
        })
    elif ec_p and ec_p["status"] == "High":
        recommendations.append({
            "parameter": "electrical_conductivity",
            "nutrient_name": "Electrical Conductivity (Salinity Control)",
            "status": "High",
            "priority": "High",
            "indicator": f"Recorded EC is {ec_p['value']} dS/m ({ec_p['sub_status']}; crop tolerance ≤ {ec_p['ec_max_safe']:.1f} dS/m).",
            "why_important": f"Excess soluble salts draw moisture away from {crop_profile['display_name']} roots, causing tip burn and stunted growth.",
            "practices": [
                "Ensure clear surface and subsurface field drainage so soluble salts do not accumulate in the root zone.",
                "Apply organic mulch and compost to reduce surface evaporation that concentrates salts near shallow roots.",
                "Where good-quality irrigation water is available, follow controlled pre-sowing leaching practices recommended by local agronomists.",
            ],
            "retest_guidance": "Retest soil EC before planting the next crop (especially salt-sensitive vegetable/pulse crops).",
        })

    # 3. Nitrogen (N)
    n_p = param_map.get("nitrogen_level")
    if n_p:
        if n_p["status"] == "Low":
            practices = [
                "Build basal soil fertility using well-decomposed compost, vermicompost, or FYM incorporated before sowing.",
                "Include a legume rotation or intercrop (e.g., Soybean, Chickpea, Green Gram, or Pigeon Pea) to enrich biological Nitrogen.",
            ]
            if crop_profile["is_legume"]:
                practices.append("Use crop-specific Rhizobium seed biofertilizer inoculation so root nodules supply biological Nitrogen naturally.")
            else:
                practices.append("Follow regional KVK / MPKV crop schedule recommendations for split nutrient timing rather than single heavy doses.")
            if soil_key == "sandy":
                practices.append("In sandy soil, combine compost with smaller, well-spaced nutrient splits to curb nitrate leaching.")

            recommendations.append({
                "parameter": "nitrogen_level",
                "nutrient_name": "Nitrogen (N)",
                "status": "Low",
                "priority": "High" if crop_profile["n_demand"] == "high" else "Medium",
                "indicator": f"Recorded Nitrogen is {n_p['value']} kg/ha (Low — below ICAR medium band 280–560 kg/ha).",
                "why_important": (
                    f"{crop_profile['display_name']} has {crop_profile['n_demand']} Nitrogen demand for leaf chlorophyll, stem growth, and yield formation."
                    + (f" ({crop_profile['stage_notes'][stage_key]})" if stage_key and stage_key in crop_profile.get("stage_notes", {}) else "")
                ),
                "practices": practices,
                "retest_guidance": "Retest available Nitrogen before your next seasonal sowing (every 6–12 months).",
            })
        elif n_p["status"] == "High":
            recommendations.append({
                "parameter": "nitrogen_level",
                "nutrient_name": "Nitrogen (N Balance)",
                "status": "High",
                "priority": "Medium",
                "indicator": f"Recorded Nitrogen is {n_p['value']} kg/ha (High — exceeds 560 kg/ha).",
                "why_important": f"Excess available Nitrogen in {crop_profile['display_name']} can cause overly soft vegetative growth, lodging in wind, and higher pest/fungal susceptibility.",
                "practices": [
                    "Avoid unnecessary supplemental nitrogenous applications; rely on existing soil reserves and regular crop monitoring.",
                    "Maintain balanced Potassium and Phosphorus availability so vegetative growth stays sturdy.",
                ],
                "retest_guidance": "Retest Nitrogen after the current crop harvest to measure remaining N reserves.",
            })

    # 4. Phosphorus (P)
    p_p = param_map.get("phosphorus_level")
    if p_p and p_p["status"] == "Low":
        practices = [
            "Incorporate Phosphorus-solubilizing biofertilizers (PSB) alongside well-decomposed organic manure to mobilize bound soil Phosphorus.",
            "Keep soil pH near 6.0–7.5 (via compost or appropriate soil conditioning), since strongly acidic or alkaline pH locks up Phosphorus.",
            "Place approved basal P sources near the root zone before sowing after consulting local KVK guidance.",
        ]
        recommendations.append({
            "parameter": "phosphorus_level",
            "nutrient_name": "Phosphorus (P)",
            "status": "Low",
            "priority": "High" if crop_profile["p_demand"] == "high" or crop_profile["is_legume"] else "Medium",
            "indicator": f"Recorded Phosphorus is {p_p['value']} kg/ha (Low — below 10 kg/ha Olsen available P).",
            "why_important": f"Phosphorus drives early root development, energy transfer, flowering, and {'Rhizobium nodulation' if crop_profile['is_legume'] else 'grain/fruit set'} in {crop_profile['display_name']}.",
            "practices": practices,
            "retest_guidance": "Retest soil Phosphorus prior to the next major planting season.",
        })
    elif p_p and p_p["status"] == "High":
        recommendations.append({
            "parameter": "phosphorus_level",
            "nutrient_name": "Phosphorus (P Balance)",
            "status": "High",
            "priority": "Info",
            "indicator": f"Recorded Phosphorus is {p_p['value']} kg/ha (High — exceeds 25 kg/ha Olsen available P).",
            "why_important": f"Soil Phosphorus reserves are already plentiful for {crop_profile['display_name']}; excessive P buildup can hinder root uptake of Zinc and Iron.",
            "practices": [
                "Skip heavy extra Phosphorus buildup and check micronutrient health (especially Zinc) on young leaves.",
                "Encourage beneficial mycorrhizal and organic soil activity through reduced soil disturbance and organic residue retention.",
            ],
            "retest_guidance": "Retest available Phosphorus annually prior to sowing.",
        })

    # 5. Potassium (K)
    k_p = param_map.get("potassium_level")
    if k_p and k_p["status"] == "Low":
        recommendations.append({
            "parameter": "potassium_level",
            "nutrient_name": "Potassium (K)",
            "status": "Low",
            "priority": "High" if crop_profile["k_demand"] == "high" else "Medium",
            "indicator": f"Recorded Potassium is {k_p['value']} kg/ha (Low — below 110 kg/ha).",
            "why_important": f"Potassium strengthens {crop_profile['display_name']} stalks, regulates water loss during dry spells, and improves fruit/tuber/grain weight and shelf life.",
            "practices": [
                "Return non-diseased crop residues and incorporate composted biomass rich in Potassium.",
                "Apply Potassium Mobilizing Biofertilizer (KMB) with organic matter to unlock native mineral Potassium.",
                "Consult local KVK/agronomy advisors for soil-test-based basal K supplementation suited to your crop.",
            ],
            "retest_guidance": "Retest Potassium after harvest, especially for K-heavy crops like Banana, Potato, Sugarcane, or Tomato.",
        })

    # 6. Organic Carbon (OC %)
    oc_p = param_map.get("organic_carbon")
    if oc_p and oc_p["status"] == "Low":
        recommendations.append({
            "parameter": "organic_carbon",
            "nutrient_name": "Organic Carbon (Soil Structure & Biology)",
            "status": "Low",
            "priority": "High",
            "indicator": f"Recorded Organic Carbon is {oc_p['value']}% (Low — below ICAR target 0.50–0.75%).",
            "why_important": f"Low Organic Carbon reduces water-holding capacity, beneficial microbes, and nutrient retention needed by {crop_profile['display_name']} throughout the season.",
            "practices": [
                "Apply well-rotted Farmyard Manure (FYM), compost, or vermicompost before land preparation.",
                "Grow and incorporate a short green manure crop (Sunnhemp or Dhaincha) before main sowing whenever rainfall/water permits.",
                "Practice crop residue mulching instead of burning stubble to steadily rebuild soil humus.",
            ],
            "retest_guidance": "Retest Organic Carbon once every 12 months to track gradual soil carbon improvement.",
        })

    # 7. Crop-Plan / Stage Context Guidance (when all core recorded metrics are balanced or to highlight active stage/plan)
    stage_note = crop_profile.get("stage_notes", {}).get(stage_key) if stage_key else None
    plan_note = None
    if crop_plan:
        plan_note = (
            f"Linked Crop Plan ({crop_plan.get('season', '')} {crop_plan.get('planning_year', '')}, "
            f"Sowing: {crop_plan.get('planned_sowing_date', '')}, Status: {crop_plan.get('status', '')})"
        )

    if not any(r["status"] in ("Low", "High") for r in recommendations):
        recommendations.insert(0, {
            "parameter": "overall_balance",
            "nutrient_name": "Balanced Soil Fertility Status",
            "status": "Normal",
            "priority": "Info",
            "indicator": f"Recorded soil pH and N/P/K/OC parameters are within favorable ranges for {crop_profile['display_name']}.",
            "why_important": stage_note or crop_profile["key_notes"],
            "practices": [
                "Continue periodic organic matter addition (compost / crop residue mulching) to sustain soil carbon and microbial activity.",
                "Follow crop rotation (including legumes where suitable) to avoid single-nutrient depletion over seasons.",
            ],
            "retest_guidance": "Repeat full laboratory soil testing every 6–12 months before major seasonal sowing.",
        })
    elif stage_note:
        recommendations.append({
            "parameter": "growth_stage_focus",
            "nutrient_name": f"Growth Stage Focus ({growth_stage})",
            "status": "Normal",
            "priority": "Info",
            "indicator": f"Active crop stage context: {growth_stage}" + (f" · {plan_note}" if plan_note else ""),
            "why_important": stage_note,
            "practices": [
                "Match soil moisture and organic/foliar monitoring to the current growth phase without exceeding recommended soil limits.",
            ],
            "retest_guidance": "Keep stage observations with your soil record for post-harvest comparison.",
        })

    attention_count = sum(1 for r in recommendations if r["status"] in ("Low", "High"))
    retest_summary = (
        "Retest soil in 3–4 months (or before the next sowing season) if corrective pH/salinity practices were applied; otherwise test annually."
        if attention_count > 0
        else "Maintain soil health records and retest every 6–12 months before seasonal sowing."
    )

    return {
        "crop_name": crop_profile["display_name"],
        "crop_key_notes": crop_profile["key_notes"],
        "growth_stage": growth_stage or None,
        "growth_stage_key": stage_key,
        "crop_plan": crop_plan,
        "analysis": analysis,
        "attention_count": attention_count,
        "recommendations": recommendations,
        "retest_guidance": retest_summary,
        "disclaimer": (
            "Recommendations are agronomic guidance based on your recorded laboratory soil test values and ICAR / NBSS&LUP reference thresholds. "
            "AgriSmart does not fabricate missing soil parameters or prescribe arbitrary chemical fertilizer dosages."
        ),
    }
