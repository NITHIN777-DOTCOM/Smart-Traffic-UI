"""
Module 5 -- CMNN (Congestion Metric Neural Network), paper Sec 5.6-5.7.

Sub-modules:
- features.py    Canonical 18-named / 25-scalar CMNN input feature schema,
                  shared by the CSV-based training pipeline (dataset.py) and
                  live inference from a TrafficState (inference.py).
- dataset.py      Loads/joins the repo-root perception CSVs into that schema
                  and derives a documented weak congestion label.
- network.py      The feedforward CMNN itself (<50k params).
- train_cmnn.py   Chronological train/val/test split, early stopping,
                  MAE/RMSE/R2, calibration plot, model+scaler checkpoints.
- inference.py    CMNN wrapper with predict(); analytical fallback if no
                  trained weights exist yet.
- feature_importance.py  Permutation importance over the 25 scalar inputs.
"""
