---
name: ml-from-scratch
description: Core machine learning, explained and coded from scratch (NumPy), and which method to pick for a job - linear/logistic regression, neurons and small networks, activation functions, gradient descent, backpropagation, overfitting and holdout tests, softmax classifiers, next-word models (how LLMs and reasoning work), autoencoders/image generation, Q-learning, recommenders (matrix factorization), naive Bayes, k-means, trees/random forest/XGBoost. Use when building or explaining any model, when predicting from sensor, log or alarm data (predictive maintenance, troubleshooting aids), classifying text, grouping unlabeled data, recommending content, or when someone asks "how does AI/ChatGPT actually work".
---

# Machine learning from scratch

Source: MachineLearningToGo (@machinelearningtogo, TikTok), playlist "ML code from scratch"
parts 1-17, plus part 23 (six algorithms) and part 46 (training is NP-hard). Every part is ~15 lines of Python/NumPy; the ideas below are the series
condensed. For "why training works although it's NP-hard", see skill `np-hard-good-enough`.

## The one loop (parts 1, 5, 8)

Every model learns the same way: **guess -> error -> small step against the error -> repeat.**
- Model = a function with dials (weights + bias). Start at zero/small random.
- **Loss** = how wrong it is (mean squared error for numbers; for yes/no, confidence given
  to the wrong answer).
- **Gradient descent:** the loss is a landscape over the dials; the slope (derivative) says
  which way is down; step against it. One pass over the data = an **epoch**.
- **Learning rate** = step size. Too big: jumps across the valley, error explodes. Too
  small: crawls forever.
- ML is curve fitting in many dimensions. The code decides *how* it learns; the data
  decides *what* - it can only learn what's in the examples ("no cats in the data, no cats learned").

```python
w = b = 0.0; lr = 0.01
for epoch in range(1000):
    dw = db = 0.0
    for x, y in data:
        err = (w*x + b) - y          # guess minus truth
        dw += err*x; db += err
    w -= lr*dw/len(data); b -= lr*db/len(data)   # step downhill
```

## Building blocks

| Part | Idea | One line |
|---|---|---|
| 1 | Linear regression | line `w*x+b` fit by gradient descent; predicts a number |
| 2 | Neuron = logistic regression | weighted sum into **sigmoid** -> confidence 0-1; we choose the cut (0.5) |
| 3 | Neural network | neurons reading neurons; XOR needs 2 hidden + 1 output; weights must start random or neurons stay identical; training often looks stuck, then "clicks" |
| 7 | Activation functions | without a curve between layers a network collapses to one straight line (XOR = 50%). Sigmoid for yes/no output, ReLU inside deep nets (cheap), softmax to pick one of many, tanh -1..1; LLMs use GLU-type |
| 9 | Backpropagation | blame for the error flows backward layer by layer; each weight's gradient = its neuron's blame x what the weight carried; all weights update at once |
| 4 | Overfitting | too many dials fit the noise. **Always hold out test data**; stop when test error is lowest (**early stopping**). Demo: best at pass 24, test error 13x worse by pass 5,000 |
| 6 | Same code, different data | one learn() function became a price predictor, a spam filter, and a song recommender |

## Applied models (parts 10-17)

- **Seeing (10):** an image is a grid of brightness numbers (16x16 = 256). 10 neurons, one
  per digit, softmax -> chances, highest wins. Each neuron's weights reshaped into the image
  are a learned stencil. 490/500 on unseen digits with only multiply and add. Deep vision
  stacks layers: edges -> loops -> faces.
- **LLM (11):** a network that guesses the next token. Softmax over vocab -> roll a weighted
  die -> append -> repeat. Always taking the top word repeats forever; sampling keeps it
  fresh. Real LLMs read the whole context, then get trained to act as an assistant.
- **"Thinking" (12):** each token gets exactly one fixed-size pass. Reasoning = the model
  writing its own notes, each note one more pass that later tokens read. Learned in training
  by rewarding notes that led to right answers. Weights don't change while it writes; notes
  don't always reflect what happened inside.
- **Image generator / autoencoder (13):** encoder squeezes 256 pixels to 2 numbers (a map),
  decoder paints 256 pixels back; train on reconstruction error. Similar items cluster on the
  map; new points give new images. Diffusion models work in a bigger space starting from noise.
- **Q-learning (14):** learns from a score, not answers (reinforcement learning). Table Q of
  scores per state x move; update `Q[s,a] = max(Q[s']) - 1`; knowledge flows back from the
  goal. The table only fits that one maze; the skill is the 16-line learner that rebuilds it.
- **Recommender (15):** matrix factorization. Each person and each item gets a small vector;
  dot product -> like chance; gradient descent on the few known likes. 87.8% vs 91% ceiling.
- **Naive Bayes (16):** count each word in spam vs normal (+1 smoothing), log-ratio score per
  word, sum them, >0 = spam. 78-95% on new mail; fooled by spam that sounds normal.
- **K-means (17):** pick K, start from K random points, assign each point to nearest center,
  move centers to the mean, repeat until still. Random starts can get stuck: run ~10 tries
  and keep the lowest total squared distance (`n_init` in scikit-learn). Used in FAISS.
- **Trees (23):** decision tree = readable yes/no questions (easy to explain). Random forest
  = many trees on random samples voting; standard for table data. Gradient boosting / XGBoost
  = small trees added one by one, each fixing leftover mistakes; usually the most accurate on
  table data.

## Which model for the job

| Job | Start with | Then |
|---|---|---|
| Predict a number (motor current vs load, cycle time, remaining life) | linear regression | gradient boosting |
| Yes/no from table data (will this fault recur, will it fail in 7 days) | logistic regression | random forest -> XGBoost |
| Explain the decision to a person on the floor | decision tree (shallow) | - |
| Classify short text (alarm text, tickets, messages, spam) | naive Bayes | small fine-tuned model / LLM |
| Group with no labels (alarm history, machine states) | k-means (several tries) | - |
| Spot odd behavior (anomaly) | distance to nearest k-means center, or autoencoder reconstruction error | - |
| Images, sound, vibration spectra | small neural net / pretrained model | - |
| Recommend (lessons, posts, parts) | matrix factorization | - |
| Learn by trial with a score (tuning in a sim) | Q-learning / RL | - |

## Rules for agents

1. **Baseline first** (mean, majority class, simple rule). A model must beat it.
2. **Hold out data the model never trains on** and report that score only. For time series
   (sensor values, alarms), split by time: train on the past, test on later data.
3. **Watch train vs test error.** Train down + test up = overfitting -> fewer dials, more
   data, or stop early.
4. Scale inputs; start weights small and random; tune the learning rate first.
5. Classic ML (scikit-learn, xgboost) beats deep learning on small table data. Use neural
   nets for images/sound/text or lots of data.
6. Simple and explainable wins on the shop floor: a person must be able to see why.
7. Report results like the series does: accuracy on unseen data, the ceiling if known, and
   the range across several runs, not one lucky run.
## Where it fits in Nymrax

- **Troubleshooting aids:** rank likely causes from sensor and alarm history (random forest or
  XGBoost), cluster alarm floods (k-means), flag abnormal motor current or cycle time (anomaly
  score), sort fault notes (naive Bayes). Use tree models when someone needs the "why".
- **Content:** recommend lessons or posts to readers (factorization); sort messages and comments.
- **Teaching:** this series' order (line -> neuron -> network -> overfitting -> uses) is a
  good template for beginner "how AI works" lessons; define every term, analogies over math.
