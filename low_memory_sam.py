"""Produce a low-memory SlimSAM graph by evaluating global attention per head.
Only for the bundled SlimSAM-77 encoder, with one 1024x1024 input at a time.
"""
import sys
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base/'local_lib'))
import onnx
from onnx import helper as H, TensorProto as T

def convert(output):
    model=onnx.load(base/'models'/'vision_encoder.onnx')
    g=model.graph
    nodes=list(g.node)
    lookup={node.name:node for node in nodes}
    for block in [2,5,8,11]:
        prefix=f'/vision_encoder/layers.{block}/attn/'
        mat,reshape,add,add2,r2,soft,cast,cast2,product=[lookup[prefix+k] for k in
            ('MatMul','Reshape_5','Add_2','Add_3','Reshape_6','Softmax','Cast_14','Cast_15','MatMul_1')]
        original=[mat,reshape,add,add2,r2,soft,cast,cast2,product]
        assert all(a.output[0] in b.input for a,b in zip(original,original[1:]))
        assert all(sum(n.output[0] in other.input for other in nodes)==1 for n in original[:-1])
        key=f'chunk_{block}_'
        built=[]
        groups=12
        def shape(name,dims):
            g.initializer.append(H.make_tensor(key+name,T.INT64,[len(dims)],dims))
            return key+name
        bias_shape=shape('bias_shape',[1,64,64,64,64])
        soft_shape=shape('soft_shape',[1,4096,4096])
        def split(name,value):
            outputs=[f'{key}{name}_{i}' for i in range(groups)]
            built.append(H.make_node('Split',[value],outputs,axis=0,name=key+name))
            return outputs
        q=split('q',mat.input[0])
        k=split('k',mat.input[1])
        v=split('v',product.input[1])
        b1=split('b1',add.input[1])
        b2=split('b2',add2.input[1])
        outputs=[]
        for j in range(groups):
            def op(typ,tag,*args,**attrs):
                out=key+tag+str(j)
                built.append(H.make_node(typ,list(args),[out],name=out,**attrs))
                return out
            z=op('MatMul','qk',q[j],k[j])
            z=op('Reshape','grid',z,bias_shape)
            z=op('Add','row',z,b1[j])
            z=op('Add','col',z,b2[j])
            z=op('Reshape','att',z,soft_shape)
            z=op('Softmax','prob',z,axis=-1)
            outputs.append(op('MatMul','result',z,v[j]))
        built.append(H.make_node('Concat',outputs,list(product.output),axis=0,name=key+'combine'))
        idx=nodes.index(product)
        nodes[idx:idx]=built
        for old in original: nodes.remove(old)
    del g.node[:]
    g.node.extend(nodes)
    onnx.checker.check_model(model)
    onnx.save(model,output)

if __name__=='__main__':
    convert(sys.argv[1])
