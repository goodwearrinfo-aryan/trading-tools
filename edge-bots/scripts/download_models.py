#!/usr/bin/env python3
"""
Model Downloader & Converter
Downloads models from HuggingFace, converts to FP8/INT4/INT8, stores in PVC
Supports: Llama3, Mixtral, Qwen2, and other architectures
"""

import os
import argparse
import asyncio
import logging
from pathlib import Path
from typing import Dict, List, Optional
import subprocess
import json

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Model configurations
MODELS = {
    "llama3-70b-fp8": {
        "hf_id": "meta-llama/Meta-Llama-3-70B-Instruct",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 8,
        "max_seq_len": 8192,
        "draft_model": "llama3-8b-fp8",
    },
    "llama3-8b-fp8": {
        "hf_id": "meta-llama/Meta-Llama-3-8B-Instruct",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 2,
        "max_seq_len": 4096,
        "draft_model": None,
    },
    "llama3-70b-int4": {
        "hf_id": "meta-llama/Meta-Llama-3-70B-Instruct",
        "quantization": ["int4"],
        "tensor_parallel": 8,
        "max_seq_len": 8192,
    },
    "llama3-8b-fp8": {
        "hf_id": "meta-llama/Meta-Llama-3-8B-Instruct",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 2,
        "max_seq_len": 4096,
    },
    "mixtral-8x7b-fp8": {
        "hf_id": "mistralai/Mixtral-8x7B-Instruct-v0.1",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 4,
        "max_seq_len": 8192,
    },
    "qwen2-72b-fp8": {
        "hf_id": "Qwen/Qwen2-72B-Instruct",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 8,
        "max_seq_len": 8192,
    },
    "mixtral-8x7b-fp8": {
        "hf_id": "mistralai/Mixtral-8x7B-Instruct-v0.1",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 4,
        "max_seq_len": 8192,
    },
    "qwen2-72b-fp8": {
        "hf_id": "Qwen/Qwen2-72B-Instruct",
        "quantization": ["fp8", "int4"],
        "tensor_parallel": 8,
        "max_seq_len": 8192,
    },
}


async def download_model(model_name: str, output_dir: Path, hf_token: Optional[str] = None) -> Path:
    """Download model from HuggingFace Hub"""
    import huggingface_hub
    from huggingface_hub import snapshot_download
    
    model_config = MODELS[model_name]
    hf_id = model_config["hf_id"]
    
    logger.info(f"Downloading {model_name} ({model_config['hf_id']})")
    
    local_dir = output_dir / model_name
    local_dir.mkdir(parents=True, exist_ok=True)
    
    snapshot_download(
        repo_id=model_config["hf_id"],
        local_dir=local_dir,
        token=hf_token,
        local_dir_use_symlinks=False,
        resume_download=True,
        max_workers=8,
    )
    
    logger.info(f"Downloaded {model_name} to {local_dir}")
    return local_dir


async def quantize_model(model_path: Path, quantization: str, output_dir: Path) -> Path:
    """Quantize model using llama.cpp or AWQ/GPTQ"""
    import subprocess
    
    output_path = output_dir / f"{model_path.name}-{quantization}"
    output_dir.mkdir(parents=True, exist_ok=True)
    
    if quantization == "int4":
        # Use llama.cpp for GGUF quantization
        cmd = [
            "python", "-m", "llama_cpp.convert",
            "--model", str(model_path),
            "--outfile", str(output_path / f"model-{quantization}.gguf"),
            "--outtype", "q4_k_m",
        ]
    elif quantization == "int8":
        cmd = [
            "python", "-m", "llama_cpp.convert",
            "--model", str(model_path),
            "--outfile", str(output_path / f"model-{quantization}.gguf"),
            "--outtype", "q8_0",
        ]
    elif quantization == "fp8":
        # Use TensorRT-LLM or vLLM FP8 quantization
        cmd = [
            "python", "-m", "tensorrt_llm.quantize",
            "--model_dir", str(model_path),
            "--output_dir", str(output_path),
            "--dtype", "fp8",
            "--calib_size", "512",
        ]
    elif quantization == "fp16":
        cmd = [
            "python", "-m", "llama_cpp.convert",
            "--model", str(model_path),
            "--outfile", str(output_path / "model-fp16.gguf"),
            "--outtype", "f16",
        ]
    else:
        raise ValueError(f"Unknown quantization: {quantization}")
    
    logger.info(f"Quantizing to {quantization}...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        logger.error(f"Quantization failed: {result.stderr}")
        raise RuntimeError(f"Quantization failed: {result.stderr}")
    
    logger.info(f"Quantized model saved to {output_dir}")
    return output_dir


async def convert_for_tensorrt(model_path: Path, output_dir: Path, tensor_parallel: int) -> Path:
    """Convert model for TensorRT-LLM"""
    import subprocess
    
    cmd = [
        "python", "-m", "tensorrt_llm.commands.build",
        "--model_dir", str(model_path),
        "--output_dir", str(output_dir),
        "--dtype", "fp8",
        "--tp_size", str(tensor_parallel),
        "--max_batch_size", "256",
        "--max_seq_len", "8192",
        "--enable_fp8",
        "--strongly_typed",
    ]
    
    logger.info(f"Converting for TensorRT-LLM (TP={tensor_parallel})...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"TensorRT conversion failed: {result.stderr}")
    
    logger.info(f"TensorRT model saved to {output_dir}")
    return output_dir


async def convert_for_vllm(model_path: Path, output_dir: Path, quantization: str) -> Path:
    """Convert model for vLLM (AWQ/GPTQ)"""
    import subprocess
    
    if quantization == "awq":
        cmd = [
            "python", "-m", "awq.quantize",
            "--model_path", str(model_path),
            "--quant_path", str(output_dir),
            "--w_bit", "4",
            "--q_group_size", "128",
            "--version", "GEMM",
        ]
    elif quantization == "gptq":
        cmd = [
            "python", "-m", "gptq.quantize",
            "--model_path", str(model_path),
            "--quant_path", str(output_dir),
            "--bits", "4",
            "--group_size", "128",
        )
    else:
        raise ValueError(f"Unknown vLLM quantization: {quantization}")
    
    logger.info(f"Converting for vLLM ({quantization})...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"vLLM conversion failed: {result.stderr}")
    
    return output_dir


async def process_model(model_name: str, base_dir: Path, hf_token: Optional[str], quantizations: List[str]):
    """Process a single model: download, quantize, convert for all backends"""
    model_config = MODELS[model_name]
    model_dir = base_dir / model_name
    model_dir.mkdir(parents=True, exist_ok=True)
    
    # 1. Download from HuggingFace
    logger.info(f"Downloading {model_name}...")
    model_path = await download_model(model_name, model_dir, hf_token)
    
    # 2. Convert for each quantization
    for quant in quantizations:
        quant_dir = model_dir / quant
        quant_dir.mkdir(parents=True, exist_ok=True)
        
        if quant in ["int4", "int8", "fp16"]:
            await quantize_model(model_path, quant, quant_dir)
        elif quant == "fp8":
            # FP8 for TensorRT-LLM / SGLang / vLLM
            tensor_parallel = MODELS[model_name]["tensor_parallel"]
            await convert_for_tensorrt(model_path, quant_dir / "tensorrt", tensor_parallel)
            
            # Also convert for vLLM/SGLang FP8
            await convert_for_vllm(model_path, quant_dir / "vllm", "fp8")
            
        elif quant in ["int4", "int8"]:
            await quantize_model(model_path, quant, quant_dir / "gguf")
            # Convert for vLLM AWQ/GPTQ
            await convert_for_vllm(model_path, quant_dir / "vllm", quant)
            
        # Save metadata
        metadata = {
            "model_name": model_name,
            "original_hf_id": MODELS[model_name]["hf_id"],
            "quantization": quant,
            "tensor_parallel": MODELS[model_name]["tensor_parallel"],
            "max_seq_len": MODELS[model_name]["max_seq_len"],
            "draft_model": MODELS[model_name].get("draft_model"),
        }
        (quant_dir / "metadata.json").write_text(json.dumps(metadata, indent=2))
    
    # Save model config for registry
    config = {
        "model_name": model_name,
        "quantizations": quantizations,
        "tensor_parallel": model_config["tensor_parallel"],
        "max_seq_len": model_config["max_seq_len"],
        "draft_model": model_config.get("draft_model"),
    }
    (model_dir / "model_config.json").write_text(json.dumps(config, indent=2))
    
    logger.info(f"Completed processing {model_name}")


async def main():
    parser = argparse.ArgumentParser(description="Download and convert models for LLM serving")
    parser.add_argument("--models", nargs="+", choices=list(MODELS.keys()), default=list(MODELS.keys()))
    parser.add_argument("--quantizations", nargs="+", default=["fp8", "int4"])
    parser.add_argument("--output-dir", type=Path, default=Path("/models"))
    parser.add_argument("--hf-token", type=str, default=None)
    parser.add_argument("--parallel", type=int, default=1)
    args = parser.parse_args()
    
    base_dir = args.output_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    
    # Process models
    if args.parallel > 1:
        semaphore = asyncio.Semaphore(args.parallel)
        async def process_with_semaphore(model_name):
            async with semaphore:
                await process_model(model_name, args.output_dir, args.hf_token, args.quantizations)
        await asyncio.gather(*[process_with_semaphore(m) for m in args.models])
    else:
        for model_name in args.models:
            await process_model(model_name, args.output_dir, args.hf_token, args.quantizations)


if __name__ == "__main__":
    asyncio.run(main())