from collections import Counter

from sklearn.base import clone, is_classifier
from sklearn.model_selection import GridSearchCV, KFold, StratifiedKFold
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor


def fit_pruned_decision_tree(
    estimator: DecisionTreeClassifier | DecisionTreeRegressor,
    features,
    targets,
    parameter_grid: dict[str, list],
):
    classification = is_classifier(estimator)
    if classification:
        smallest_class = min(Counter(targets).values())
        if smallest_class >= 2:
            cv = StratifiedKFold(
                n_splits=min(5, smallest_class),
                shuffle=True,
                random_state=42,
            )
        else:
            cv = KFold(
                n_splits=min(5, len(targets)),
                shuffle=True,
                random_state=42,
            )
        scoring = "accuracy"
    else:
        cv = KFold(
            n_splits=min(5, len(targets)),
            shuffle=True,
            random_state=42,
        )
        scoring = "neg_mean_absolute_error"

    path_estimator = clone(estimator).set_params(max_depth=None, ccp_alpha=0.0)
    pruning_path = path_estimator.cost_complexity_pruning_path(features, targets)
    alpha_values = pruning_path.ccp_alphas
    alpha_indices = {
        round(index * (len(alpha_values) - 1) / 2)
        for index in range(3)
    }
    parameter_grid = {
        **parameter_grid,
        "ccp_alpha": [float(alpha_values[index]) for index in sorted(alpha_indices)],
    }

    search = GridSearchCV(
        estimator,
        parameter_grid,
        scoring=scoring,
        cv=cv,
        refit=True,
        error_score="raise",
    )
    search.fit(features, targets)
    return search.best_estimator_
